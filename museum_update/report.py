"""Human-readable reports and shift records."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .controller import STATE_LABELS, boot_block_reason


def shifts_remaining(state: Dict[str, Any]) -> int:
    clock = state["clock"]
    return max(0, int(clock["deadline_shift"]) - int(clock["shift"]))


def conclusion(machine: Dict[str, Any], state: Dict[str, Any]) -> str:
    mid = machine["id"]
    status = machine.get("state")
    last = machine.get("last_boot") or {}
    if status == "gen6_committed":
        return f"{mid} 最终运行第 6 代；回旧版的桥已烧，最低代次={machine['min_boot_generation']}。"
    if status == "gen6_active_uncommitted":
        return f"{mid} 最近实际启动第 6 代且自检合格，但尚未烧桥；第 5 代仍可按条件回退。"
    if status == "rolled_back_gen5":
        return f"{mid} 最终实际运行第 5 代（失败后已恢复）；尚未烧桥。"
    if status == "gen5_active":
        return f"{mid} 最终实际运行第 5 代。"
    if status == "trial_awaiting_boot":
        return f"{mid} 第 6 代仅写入/切换到试启槽，尚无开机合格回执，不能算接班。"
    if status == "disabled_repair_required":
        reason = machine.get("disabled_reason", "无法原地恢复")
        return f"{mid} 已停用，没有系统在运行；原因：{reason}。"
    if status == "retired_stopped":
        return f"{mid} 到班点后停用：第 5 代被禁止启动，第 6 代没有最近合格记录可承诺。"
    return f"{mid} 状态 {status}；最近开机记录={last}。"


def format_overview(state: Dict[str, Any]) -> str:
    shift = state["clock"]["shift"]
    deadline = state["clock"]["deadline_shift"]
    lines = [
        "馆内终端本地更新控制器",
        f"逻辑班点: 第 {shift} 班 / 统一停用点: 第 {deadline} 班 / 剩余班数: {shifts_remaining(state)}",
        "",
        "机器号  名称  当前状态  现役槽/代次  试启槽  最低代次  桥  最近实际开机",
        "------  ----  --------  -----------  ------  --------  --  ------------",
    ]
    for mid, m in state["machines"].items():
        active = m["slots"].get(m["active_slot"], {})
        last = m.get("last_boot") or {}
        last_text = (
            f"{last.get('generation')}代/{last.get('result')}@班{last.get('shift')}"
            if last
            else "无记录"
        )
        bridge = "已烧" if m["bridge_burned"] else "未烧"
        lines.append(
            "  ".join(
                [
                    mid,
                    m["label"],
                    STATE_LABELS.get(m["state"], m["state"]),
                    f"{m['active_slot']}:{active.get('generation', '空')}代",
                    str(m.get("trial_slot") or "-"),
                    str(m["min_boot_generation"]),
                    bridge,
                    last_text,
                ]
            )
        )
    return "\n".join(lines)


def _event_result(event: Dict[str, Any]) -> str:
    kind = event["kind"]
    if kind.endswith("_pass") or kind == "rollback_recovery":
        return "pass"
    if kind.endswith("_fail"):
        return "fail"
    if kind == "boot_blocked":
        return "blocked"
    if kind == "bridge_burned":
        return "commit"
    if kind in ("install_rejected", "machine_disabled", "retired_without_new_commit"):
        return "stop"
    return "-"


def shift_rows(state: Dict[str, Any], machine_id: Optional[str] = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for event in state.get("events", []):
        if machine_id and event.get("machine") != machine_id:
            continue
        details = event.get("details", {})
        rows.append(
            {
                "seq": event["seq"],
                "shift": event["shift"],
                "machine": event.get("machine") or "-",
                "kind": event["kind"],
                "generation": details.get("generation", ""),
                "result": _event_result(event),
                "message": event["message"],
            }
        )
    return rows


def format_shift_records(state: Dict[str, Any], machine_id: Optional[str] = None) -> str:
    rows = shift_rows(state, machine_id)
    lines = ["班  序号  机器  结果     代次  事件 / 说明", "--  ----  ----  -------  ----  ----------"]
    for r in rows:
        lines.append(
            f"{r['shift']:<2}  {r['seq']:<4}  {r['machine']:<4}  {r['result']:<7}  "
            f"{str(r['generation']):<4}  [{r['kind']}] {r['message']}"
        )
    return "\n".join(lines)


def format_machine_report(state: Dict[str, Any], machine_id: str) -> str:
    try:
        m = state["machines"][machine_id]
    except KeyError as exc:
        raise KeyError(f"未知机器号: {machine_id}") from exc

    shift = state["clock"]["shift"]
    lines: List[str] = []
    lines.append(f"# {machine_id}（{m['label']} / {m['serial']}）")
    lines.append("")
    lines.append(f"- 当前状态: **{STATE_LABELS.get(m['state'], m['state'])}** (`{m['state']}`)")
    lines.append(f"- 解释: {conclusion(m, state)}")
    lines.append(
        f"- 班点: 第 {shift} 班；距第 {state['clock']['deadline_shift']} 班停用点还有 "
        f"{shifts_remaining(state)} 个计数单位"
    )
    lines.append(
        f"- 启动槽: active={m['active_slot']}, trial={m.get('trial_slot') or '-'}, "
        f"rollback={m.get('rollback_slot') or '-'}"
    )
    for slot_name in sorted(m["slots"]):
        slot = m["slots"][slot_name]
        lines.append(
            f"  - {slot_name}: 第{slot.get('generation')}代, status={slot.get('status')}, "
            f"last_result={slot.get('last_result')}, set={str(slot.get('set_digest'))[:24]}…"
        )
    lines.append(
        f"- 最低可启动代次: {m['min_boot_generation']}（单调上升）；"
        f"回旧版桥: {'已烧毁/不可逆' if m['bridge_burned'] else '仍在'}"
    )
    old_gen = state["clock"]["retired_generation"]
    old_allowed = boot_block_reason(state, m, old_gen, shift) is None
    lines.append(f"- 第 {old_gen} 代在当前班点是否还能启动: {'是' if old_allowed else '否'}")
    lines.append(f"- 连续合格自检: {m.get('consecutive_good', 0)}")
    lines.append("- 有据可查的回退条件:")
    lines.append(f"  - {m['rollback_conditions']['human']}")

    if m.get("failures"):
        lines.append("- 已经见到的失败:")
        for f in m["failures"]:
            lines.append(
                f"  - 班{f['shift']} {f['slot']}槽/第{f['generation']}代 "
                f"回执 {f['receipt_id']}: {f.get('note') or '自检失败'}"
            )
    else:
        lines.append("- 已经见到的失败: 无")

    if m.get("decision"):
        d = m["decision"]
        lines.append("- 不可逆承诺记录:")
        lines.append(
            f"  - 班{d['shift']} 由 {d['by']} 执行；{d['old_min_boot_generation']}→"
            f"{d['new_min_boot_generation']}；理由: {d['reason']}"
        )

    if m.get("field_operations"):
        lines.append("- 现场操作:")
        for op in m["field_operations"]:
            lines.append(f"  - 班{op['shift']} {op['operator']}: {op['operation']}（{op['contract']}）")

    lines.append("")
    lines.append("## 历次试启动/恢复回执")
    if not m.get("receipts"):
        lines.append("- 无")
    for r in m["receipts"]:
        note = f"；{r['note']}" if r.get("note") else ""
        lines.append(
            f"- {r['receipt_id']} 班{r['shift']} {r['slot']}槽 第{r['generation']}代 "
            f"{r['kind']}={r['result']} (sig {r['signature'][:12]}…){note}"
        )

    lines.append("")
    lines.append("## 班次时间线")
    for row in shift_rows(state, machine_id):
        lines.append(f"- 班{row['shift']} #{row['seq']} [{row['kind']}] {row['message']}")
    lines.append("")
    return "\n".join(lines)


def format_all_markdown(state: Dict[str, Any]) -> str:
    parts = ["# 三台模拟机最终记录", "", "```text", format_overview(state), "```", ""]
    for mid in sorted(state["machines"]):
        parts.append(format_machine_report(state, mid))
    parts.append("## 全班次记录")
    parts.append("")
    parts.append("```text")
    parts.append(format_shift_records(state))
    parts.append("```")
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Seal-clip lending reports
# --------------------------------------------------------------------------- #
def _fmt_specs(mapping: Optional[Dict[str, Any]]) -> str:
    if not mapping:
        return "—"
    return " ".join(f"{spec}:{value}" for spec, value in sorted(mapping.items()))


def format_trial_boots(env: Dict[str, Any], group: Optional[str] = None) -> str:
    """Queryable per-machine boot records, including old-version trials."""
    lines = ["# 单机启动记录（含旧版）", ""]
    groups = sorted(env.get("machines", {})) if not group else [group]
    for gid in groups:
        current = _current_reader(env, gid)
        machine = env.get("machines", {}).get(gid, {})
        lines.append(f"## {gid}（{machine.get('label', gid)}）")
        lines.append(f"- 当前实际接班组件摘要: {current or '无'}")
        receipts = machine.get("receipts", [])
        if receipts:
            lines.append("- 控制器开机回执:")
            for r in receipts:
                lines.append(
                    f"  - 回执={r.get('receipt_id') or '—'} 槽={r.get('slot') or '—'} "
                    f"代次={r.get('generation')} 类型={r.get('kind') or '—'} 结果={r.get('result')}"
                    + (f" 备注={r['note']}" if r.get("note") else "")
                )
        boots = env.get("trial_boots", {}).get(gid, [])
        if boots:
            lines.append("- 领夹业务登记的设备证据试启:")
            for boot in boots:
                version = "旧版 / old" if boot.get("old_version") else "在役 / current"
                lines.append(
                    f"  - 班{boot['shift']} 回执={boot.get('receipt') or '—'} 结果={boot.get('result') or '—'} "
                    f"摘要={boot.get('reader_digest') or '—'} 版本={version} 选定步骤={boot.get('step_selected') or '—'}"
                    + (f" 备注={boot['note']}" if boot.get("note") else "")
                )
        if not receipts and not boots:
            lines.append("- 尚无可查的试启记录")
        lines.append("")
    return "\n".join(lines)


def _current_reader(env: Dict[str, Any], group: str) -> Optional[str]:
    from . import lending

    machine = env.get("machines", {}).get(group)
    return lending.successor_reader_digest(machine) if machine else None


def format_bound(explain: Dict[str, Any]) -> str:
    lines = [f"# {explain['group']}（{explain.get('label')}）总占用上界", ""]
    if explain.get("error"):
        lines.append(f"- ⚠️ {explain['error']}")
        lines.append(f"- 实际接班组件摘要: {explain.get('reader_digest') or '无'}")
        lines.append(f"- 在役签单步骤: {explain.get('step') or '—'}")
        lines.append(f"- 已借在手: {_fmt_specs(explain.get('held'))}")
        if explain.get("ignored_preinstalled"):
            lines.append(f"- 已忽略的非现役预装槽: {', '.join(explain['ignored_preinstalled'])}")
        return "\n".join(lines)
    lines.append(f"- 实际接班组件摘要: {explain.get('reader_digest')}")
    lines.append(f"- 在役签单步骤: {explain.get('step')}")
    lines.append(f"- 来源试启回执: {explain.get('trial_receipt') or '—'}")
    lines.append(f"- 已借在手: {_fmt_specs(explain.get('held'))}")
    if explain.get("ignored_preinstalled"):
        lines.append(f"- 已按“实际接班摘要”忽略的非现役预装槽: {', '.join(explain['ignored_preinstalled'])}")
    lines.append(f"- 各规格总占用上界（分项承保）: {_fmt_specs(explain.get('upper_limit'))}")
    lines.append("")
    lines.append("## 每个规格：上界 / 达到该数的路径 / 来自哪次试启")
    for spec, info in sorted(explain.get("specs", {}).items()):
        path = " → ".join(info.get("peak_path") or [])
        lines.append(
            f"- 规格 {spec}: 上界 {info['upper_limit']}（路径峰值 {info['route_peak']}，"
            f"已借在手 {info['held']}）；路径 `{path}`，于步骤 `{info.get('initiating_borrow')}` 达到；"
            f"来自试启回执 {info.get('from_trial_receipt') or '—'}；"
            f"{'分项独立承保' if info.get('underwritten_separately') else ''}"
        )
    return "\n".join(lines)


def format_ledger(entry: Dict[str, Any]) -> str:
    lines = [
        "# 封夹员当班台账",
        "",
        f"- 班点: 第 {entry['shift']} 班",
        f"- 实存: {_fmt_specs(entry['stock'])}；移交外库: {_fmt_specs(entry.get('external'))}；"
        f"各组在手: {_fmt_specs(entry.get('held_by_spec'))}；可用: {_fmt_specs(entry.get('available'))}",
        f"- 见证次序（全部在办组依次拿齐上界并结案）: "
        f"{' → '.join(entry['feasibility']['order']) if entry['feasibility']['order'] else '暂无可行次序'}"
        f"；峰值 {_fmt_specs(entry['feasibility'].get('peak'))}",
        f"- 当前可行性: {entry['feasibility']['status']}",
    ]
    if entry["feasibility"].get("blocking_specs"):
        lines.append(f"- 卡住各组的规格: {_fmt_specs({s: s for s in entry['feasibility']['blocking_specs']})}")
    if entry["feasibility"].get("missing_evidence"):
        lines.append(f"- 留待补证（缺在役签单）: {', '.join(entry['feasibility']['missing_evidence'])}")
    lines.append("")
    lines.append("| 组 | 状态 | 签单步骤 | 已借在手 | 担保上界 | 借据 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for row in entry["groups"]:
        lines.append(
            f"| {row['group']} | {row['status']} | {row.get('step') or '—'} | {_fmt_specs(row.get('held'))} | "
            f"{_fmt_specs(row.get('upper_limit')) if not row.get('awaiting_evidence') else '留待补证'} | "
            f"{row.get('slip') or '—'} |"
        )
    if entry["tickets"]:
        lines += ["", "## 借据与请求", "", "| 借据 | 组 | 方向 | 规格 | 只数 | 状态 | 班 |", "| --- | --- | --- | --- | --- | --- | --- |"]
        for t in entry["tickets"]:
            lines.append(
                f"| {t['slip'][:19]}… | {t['group']} | {t['flow']} | {t['spec']} | {t['count']} | {t['status']} | {t['shift']} |"
            )
    if entry.get("events"):
        lines += ["", "## 当班事件", ""]
        for event in entry["events"]:
            detail = " ".join(f"{k}={v}" for k, v in event.items() if k in ("slip", "cause", "order", "peak", "returned"))
            lines.append(f"- 班{event['shift']} [{event['kind']}] {event.get('group') or '-'} {detail}".rstrip())
    return "\n".join(lines)
