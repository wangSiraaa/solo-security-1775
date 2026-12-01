"""Seal-clip lending: route-bound upper limits, live allocation and safe release.

This module models the "封夹" (seal-clip) business that runs alongside the
terminal update controller.  It is a *pure, deterministic* engine: the CLI
mutates the shared lending environment in place and persists it through
:class:`museum_update.store.Store`.

Vocabulary
----------
group / 在办组
    One open case, keyed by machine id (甲=M1, 乙=M2, 丙=M3 …).  While the case
    is open the group keeps the clips it has been lent; they all come back at
    ``close``.
step / 工序
    An approved, in-service work step.  Each step names the reader digest of
    the component that is licensed to walk it.
route / 走法 (有向无环图)
    A DAG.  A node's ``adds`` is the clip volume that node *newly* occupies;
    walking a path accumulates it and nothing is returned until case close.
upper limit / 上界
    Per specification: the maximum live count reachable along any path of the
    group's granted route (or the count already held, whichever is larger).
    Different specs are underwritten **separately**, even when their max paths
    differ.
keeper / 封夹员
    Tracks real stock (实存), signed lending slips (借据), completed requests
    and provisional extra lending (临时增借).  Before a clip moves the keeper
    must pre-record the extra and prove that an order exists in which every
    open group can reach its guaranteed peak and finish.

Evidence rule
-------------
The walk actually granted to a group is chosen by the reader digest of the
component that *actually took over*: the machine's **active slot**, which must
be approved and good.  A merely preinstalled non-active slot is not evidence
and is ignored.  If the successor digest has no in-service route order, the
group waits for supplementary evidence ("少了在役版本的工序签单，留待补证").

Idempotency
-----------
A slip id is content-addressed.  Re-submitting a completed slip deducts
nothing.  Releasing/returning a case allows re-deliberation of pending slips.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional, Tuple


READER_PATH = "components/reader.pack"
GEN5_READER = "sha256:cd06575c7e7d4ed3fb012613d4715eb92dcc49d2b50b553aef3bbf6cc5b18516"
GEN6_READER = "sha256:3cd4bbcf18c7155619a2eebd55db1f6692934ab1f338c01566dca803f982b329"
DEFAULT_STOCK = {"S": 4}


# --------------------------------------------------------------------------- #
# Validation / DAG parsing
# --------------------------------------------------------------------------- #
def _require_int(value: Any, what: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} 必须是整数: {value!r}")
    if value < minimum:
        raise ValueError(f"{what} 不能小于 {minimum}: {value}")
    return value


def _spec_map(adds: Any) -> Dict[str, int]:
    if adds is None:
        return {}
    if not isinstance(adds, dict):
        raise ValueError(f"规格占用必须是对象: {adds!r}")
    out: Dict[str, int] = {}
    for spec, count in adds.items():
        if not isinstance(spec, str) or not spec:
            raise ValueError(f"规格名必须是非空字符串: {spec!r}")
        out[spec] = _require_int(count, f"规格 {spec} 的占用只数")
    return out


def _parse_steps(route: Any) -> Tuple[str, Dict[str, Tuple[Dict[str, int], List[str]]]]:
    if not isinstance(route, dict):
        raise ValueError("工序走法必须是 JSON 对象")
    raw = route.get("steps")
    if isinstance(raw, dict):
        items: Dict[str, Dict[str, Any]] = {str(k): dict(v or {}) for k, v in raw.items()}
    elif isinstance(raw, list):
        items = {}
        for entry in raw:
            if not isinstance(entry, dict) or "name" not in entry:
                raise ValueError("工序步骤列表的每一项都必须带 name")
            items[str(entry["name"])] = dict(entry)
    else:
        raise ValueError("工序走法缺少 steps")

    start = route.get("start")
    if start is None:
        entries = [
            name
            for name, step in items.items()
            if not any(name in [str(t) for t in (step.get("next") or [])] for step in items.values())
        ]
        if len(entries) != 1:
            raise ValueError("工序走法必须显式给出 start，或恰好有一个入口步")
        start = entries[0]
    start = str(start)
    if start not in items:
        raise ValueError(f"工序走法起点 {start!r} 不在步骤中")

    parsed: Dict[str, Tuple[Dict[str, int], List[str]]] = {}
    for name, step in items.items():
        adds = _spec_map(step.get("adds") or {})
        nxt = step.get("next") or []
        if not isinstance(nxt, list):
            raise ValueError(f"步骤 {name} 的 next 必须是列表")
        for target in nxt:
            if str(target) not in items:
                raise ValueError(f"步骤 {name} 指向未知后继 {target!r}")
        parsed[name] = (adds, [str(t) for t in nxt])
    return start, parsed


def route_topology(route: Any) -> List[str]:
    """Stable skeleton (start + each node's successor set) for version checks."""
    start, parsed = _parse_steps(route)
    parts = [f"S>{start}"]
    for name in sorted(parsed):
        parts.append(f"{name}->{','.join(sorted(parsed[name][1]))}")
    return parts


def analyze_route(route: Any) -> Dict[str, int]:
    """Maximum live clip count per spec reachable along any path from start."""
    start, parsed = _parse_steps(route)
    best: Dict[str, int] = {}
    stack: List[Tuple[str, Dict[str, int], frozenset[str]]] = [(start, {}, frozenset())]
    while stack:
        node, live, seen = stack.pop()
        if node in seen:
            continue
        adds, nxt = parsed[node]
        now = dict(live)
        for spec, count in adds.items():
            now[spec] = now.get(spec, 0) + count
        for spec, value in now.items():
            best[spec] = max(best.get(spec, 0), value)
        for target in nxt:
            stack.append((target, now, seen | {node}))
    return best


def peak_path(route: Any, spec: str) -> Tuple[int, List[str]]:
    """The path from start that reaches the maximum live ``spec`` count."""
    start, parsed = _parse_steps(route)
    stack: List[Tuple[str, List[str], int, frozenset[str]]] = [(start, [start], 0, frozenset())]
    best, best_path = 0, [start]
    while stack:
        node, path, live, seen = stack.pop()
        if node in seen:
            continue
        live += parsed[node][0].get(spec, 0)
        if live > best:
            best, best_path = live, path
        for target in parsed[node][1]:
            stack.append((target, path + [target], live, seen | {node}))
    return best, best_path


# --------------------------------------------------------------------------- #
# Successor reader digest (active + good; preinstalled non-active ignored)
# --------------------------------------------------------------------------- #
def _pass_receipt(machine: Dict[str, Any], slot: str, generation: int) -> Optional[Dict[str, Any]]:
    for receipt in machine.get("receipts", []):
        if (
            receipt.get("slot") == slot
            and receipt.get("generation") == generation
            and receipt.get("result") == "pass"
        ):
            return receipt
    return None


def successor_reader_digest(machine: Dict[str, Any]) -> Optional[str]:
    active = machine.get("active_slot")
    slot = (machine.get("slots") or {}).get(active)
    if not isinstance(slot, dict) or slot.get("approved") is not True:
        return None
    if slot.get("status") != "good":
        return None
    digest = (slot.get("file_digests") or {}).get(READER_PATH)
    return str(digest) if digest else None


def successor_receipt(machine: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    active = machine.get("active_slot")
    slot = (machine.get("slots") or {}).get(active) or {}
    receipt = _pass_receipt(machine, active, int(slot.get("generation", 0)))
    if receipt is not None:
        return receipt
    # Factory-seeded generations have no trial receipt; label the takeover source.
    if int(slot.get("generation", 0)) <= 5:
        return {"receipt_id": "FACTORY-GEN5", "slot": active, "generation": slot.get("generation"), "result": "factory"}
    return None


def group_step(env: Dict[str, Any], group_id: str) -> Optional[str]:
    machine = env["machines"].get(group_id)
    if not machine:
        return None
    digest = successor_reader_digest(machine)
    if digest is None:
        return None
    for step, spec in env.get("steps", {}).items():
        if spec.get("reader_digest") == digest:
            return step
    return None


def nonactive_preinstalled_digests(env: Dict[str, Any], group_id: str) -> List[str]:
    machine = env["machines"].get(group_id, {})
    active = machine.get("active_slot")
    active_digest = successor_reader_digest(machine)
    out: List[str] = []
    for slot_name, slot in (machine.get("slots") or {}).items():
        if slot_name == active:
            continue
        digest = (slot.get("file_digests") or {}).get(READER_PATH)
        if digest and digest in env.get("routes", {}) and digest != active_digest:
            out.append(str(digest))
    return out


def _step_route(env: Dict[str, Any], step: str) -> Dict[str, Any]:
    for digest in env["steps"][step].get("routes", {}):
        return env["routes"][digest]
    raise ValueError(f"在役工序签单 {step} 没有任何已登记走法")


def _step_limits(env: Dict[str, Any], step: str) -> Dict[str, int]:
    limits: Dict[str, int] = {}
    for digest in env["steps"][step].get("routes", {}):
        for spec, value in analyze_route(env["routes"][digest]).items():
            limits[spec] = max(limits.get(spec, 0), value)
    return limits


def group_bound(
    env: Dict[str, Any], group_id: str, *, held: Optional[Dict[str, int]] = None
) -> Optional[Dict[str, int]]:
    """Per-spec upper limit (already-held clips count *within* it)."""
    state = env["groups"].get(group_id)
    if state is None or state.get("status") == "released":
        return None
    step = group_step(env, group_id)
    if step is None:
        return None
    route_peak = _step_limits(env, step)
    holdings = state.get("held", {}) if held is None else held
    specs = set(route_peak) | set(holdings)
    return {spec: max(int(route_peak.get(spec, 0)), int(holdings.get(spec, 0))) for spec in specs}


# --------------------------------------------------------------------------- #
# Projection and feasibility
# --------------------------------------------------------------------------- #
def _stock(env: Dict[str, Any]) -> Dict[str, int]:
    raw = env["clip_keeper"].get("stock", {})
    if isinstance(raw, int):
        return {"S": int(raw)}
    return {str(k): int(v) for k, v in raw.items()}


def _effective_projection(env: Dict[str, Any], *, include_pending: bool = True) -> Dict[str, Any]:
    keeper = env["clip_keeper"]
    held = {gid: dict(group.get("held", {})) for gid, group in env["groups"].items()}
    external: Dict[str, int] = dict(keeper.get("external", {}))
    if include_pending:
        for ticket in keeper.get("tickets", {}).values():
            if ticket.get("status") != "pending":
                continue
            if ticket.get("flow", "in") == "in":
                group_held = held.setdefault(ticket["group"], {})
                group_held[ticket["spec"]] = int(group_held.get(ticket["spec"], 0)) + int(ticket["count"])
            else:
                external[ticket["spec"]] = int(external.get(ticket["spec"], 0)) + int(ticket["count"])
    stock = _stock(env)
    effective = {spec: stock.get(spec, 0) - int(external.get(spec, 0)) for spec in set(stock) | set(external)}
    return {"held": held, "external": external, "stock": stock, "effective_stock": effective}


def _open_groups(env: Dict[str, Any]) -> List[str]:
    return [gid for gid, g in env["groups"].items() if g.get("status") != "released"]


def _all_orders(items: List[str]) -> Iterable[List[str]]:
    if not items:
        yield []
        return
    for index, item in enumerate(items):
        for rest in _all_orders(items[:index] + items[index + 1:]):
            yield [item] + rest


def _peaks(order: List[str], bounds: Dict[str, Dict[str, int]], held: Dict[str, Dict[str, int]]) -> Dict[str, int]:
    """For each spec, the maximum live count over the sequential finish order."""
    peak: Dict[str, int] = {}
    for i, gid in enumerate(order):
        live: Dict[str, int] = dict(bounds[gid])
        for other in order[i + 1:]:
            for spec, count in held.get(other, {}).items():
                live[spec] = live.get(spec, 0) + int(count)
        for spec, count in live.items():
            peak[spec] = max(peak.get(spec, 0), int(count))
    return peak


def _search(
    bounds: Dict[str, Dict[str, int]],
    held: Dict[str, Dict[str, int]],
    effective_stock: Dict[str, int],
) -> Dict[str, Any]:
    orders = list(_all_orders(sorted(bounds)))
    single_too_big = [
        gid
        for gid, bound in bounds.items()
        if any(int(v) > effective_stock.get(spec, 0) for spec, v in bound.items())
    ]
    best: Optional[List[str]] = None
    best_key: Optional[Tuple[int, int, tuple, tuple]] = None
    for order in orders:
        peaks = _peaks(order, bounds, held)
        feasible = all(int(v) <= effective_stock.get(spec, 0) for spec, v in peaks.items())
        total = sum(int(v) for v in peaks.values())
        key = (0 if feasible else 1, total, tuple(tuple(sorted(bounds[g].items())) for g in order), tuple(order))
        if best_key is None or key < best_key:
            best_key, best = key, order
    if best is None:
        return {"ok": True, "order": [], "peak": {}, "single_too_big": single_too_big}
    peaks = _peaks(best, bounds, held)
    ok = all(int(v) <= effective_stock.get(spec, 0) for spec, v in peaks.items()) and not single_too_big
    return {
        "ok": ok,
        "order": best,
        "peak": peaks,
        "single_too_big": single_too_big,
        "min_overflow": {s: max(0, v - effective_stock.get(s, 0)) for s, v in peaks.items()},
    }


def evaluate(env: Dict[str, Any], *, include_pending: bool = True) -> Dict[str, Any]:
    projection = _effective_projection(env, include_pending=include_pending)
    bounds: Dict[str, Dict[str, int]] = {}
    missing: List[str] = []
    for gid in _open_groups(env):
        bound = group_bound(env, gid, held=projection["held"].get(gid, {}))
        if bound is None:
            missing.append(gid)
        else:
            bounds[gid] = bound
    base = {
        "effective_stock": projection["effective_stock"],
        "bounds": bounds,
        "missing_evidence": missing,
        "held": projection["held"],
        "external": projection["external"],
    }
    if missing:
        base.update({"status": "awaiting-evidence", "order": [], "peak": {}, "single_too_big": [], "blocking_specs": []})
        return base
    search = _search(bounds, projection["held"], projection["effective_stock"])
    if search["single_too_big"] or not search["ok"]:
        status = "stock-shortage" if search["single_too_big"] else "deadlock"
        base.update({"status": status, "order": search["order"], "peak": search["peak"], "single_too_big": search["single_too_big"]})
        base["blocking_specs"] = sorted(
            {s for b in bounds.values() for s in b if b[s] > projection["effective_stock"].get(s, 0)}
        ) or sorted({s for b in bounds.values() for s in b})
        return base
    base.update({"status": "feasible", "order": search["order"], "peak": search["peak"], "single_too_big": [], "blocking_specs": []})
    return base


# --------------------------------------------------------------------------- #
# Slips / request / issue / release
# --------------------------------------------------------------------------- #
def _slip_id(ticket: Dict[str, Any]) -> str:
    body = json.dumps(
        {
            "group": ticket["group"],
            "flow": ticket.get("flow", "in"),
            "spec": ticket["spec"],
            "count": int(ticket["count"]),
            "shift": int(ticket["shift"]),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "slip:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def _event(env: Dict[str, Any], kind: str, group: Optional[str], **details: Any) -> None:
    events = env["clip_keeper"].setdefault("events", [])
    events.append({"seq": len(events) + 1, "shift": int(env["clock"]["shift"]), "kind": kind, "group": group, **details})


def _classify(env: Dict[str, Any], flow: str) -> Dict[str, Any]:
    current = evaluate(env, include_pending=True)
    current["cause"] = None
    if current["status"] == "awaiting-evidence":
        current["cause"] = "supplement"
        return current
    if current["status"] == "feasible":
        return current
    base = evaluate(env, include_pending=False)
    if base["status"] in ("stock-shortage", "deadlock") and base["status"] != "feasible":
        # Already impossible before this request.
        current["cause"] = "stock-shortage" if base["status"] == "stock-shortage" else "deadlock"
    elif current["status"] == "stock-shortage":
        current["cause"] = "out-transfer" if flow == "out" else "over-allocated"
    else:
        current["cause"] = "deadlock"
    return current


_CAUSE_REASON = {
    "supplement": "缺少在役版本的工序签单：留待补证",
    "over-allocated": "增领后在办组担保上界已超出实存（已经超额），不能冒充现货不足",
    "stock-shortage": "现货本身不足以让各组拿齐上界（现货不足）",
    "out-transfer": "把夹移交外库后实存不足以让各组拿齐上界；原领夹应缓发",
    "deadlock": "增领后没有任何次序能让全部组依次拿齐上界并结案，会卡死后续",
}


def request(
    env: Dict[str, Any],
    group_id: str,
    spec: str,
    count: int,
    *,
    flow: str = "in",
    slip: Optional[str] = None,
) -> Dict[str, Any]:
    """Pre-record a lending request; no clip has moved yet."""
    count = _require_int(count, "申请只数", minimum=1)
    if flow not in ("in", "out"):
        raise ValueError("flow 只能是 in 或 out")
    if not isinstance(spec, str) or not spec:
        raise ValueError("规格名必须是非空字符串")
    group = env["groups"].get(group_id)
    if group is None:
        raise ValueError(f"{group_id} 尚未开案")
    if group.get("status") == "released":
        raise ValueError(f"{group_id} 已结案；如需再议请重新开案")

    keeper = env["clip_keeper"]
    tickets = keeper.setdefault("tickets", {})
    slip_id = slip or _slip_id(
        {"group": group_id, "flow": flow, "spec": spec, "count": count, "shift": int(env["clock"]["shift"])}
    )
    existing = tickets.get(slip_id)
    if existing is not None and existing.get("status") == "completed":
        verdict = evaluate(env, include_pending=True)
        return {
            "decision": "approved",
            "idempotent": True,
            "slip": slip_id,
            "reason": "同一借据此前已完成；重复提交不再扣夹",
            "order": verdict["order"],
            "upper_limit": group_bound(env, group_id),
        }

    if existing is None:
        existing = {
            "slip": slip_id,
            "group": group_id,
            "flow": flow,
            "spec": spec,
            "count": count,
            "shift": int(env["clock"]["shift"]),
            "status": "pending",
        }
        tickets[slip_id] = existing
    elif existing.get("status") in ("pending", "suspended"):
        # Re-deliberation: refresh the ticket with the current request.
        existing.update({"group": group_id, "flow": flow, "spec": spec, "count": count})
        existing["status"] = "pending"
    verdict = _classify(env, flow)
    if verdict["status"] == "feasible":
        existing["status"] = "pending"
        _event(env, "request-approved", group_id, slip=slip_id, spec=spec, count=count, flow=flow,
               order=verdict["order"], peak=verdict["peak"])
        return {
            "decision": "approved",
            "slip": slip_id,
            "reason": "预记增领后仍可排出全部组依次拿齐上界并结案的次序；可以发夹",
            "order": verdict["order"],
            "peak": verdict["peak"],
            "upper_limit": group_bound(env, group_id),
            "flow": flow,
        }
    if verdict["cause"] == "supplement":
        existing["status"] = "suspended"
        _event(env, "request-suspended", group_id, slip=slip_id, cause="supplement")
        return {
            "decision": "supplement",
            "slip": slip_id,
            "reason": _CAUSE_REASON["supplement"],
            "missing_evidence": verdict["missing_evidence"],
        }
    existing["status"] = "suspended"
    _event(env, "request-suspended", group_id, slip=slip_id, cause=verdict["cause"])
    return {
        "decision": "suspended",
        "cause": verdict["cause"],
        "slip": slip_id,
        "reason": _CAUSE_REASON[verdict["cause"]],
        "order_that_would_block": verdict["order"],
        "peak": verdict["peak"],
        "effective_stock": verdict["effective_stock"],
        "blocking_specs": verdict.get("blocking_specs", []),
    }


def issue(env: Dict[str, Any], slip_id: str) -> Dict[str, Any]:
    """Really move a slip's clips, but only after an order certifies it is safe."""
    keeper = env["clip_keeper"]
    ticket = keeper.get("tickets", {}).get(slip_id)
    if ticket is None:
        raise ValueError(f"没有该借据: {slip_id}")
    if ticket.get("status") == "completed":
        return {
            "decision": "approved",
            "idempotent": True,
            "slip": slip_id,
            "reason": "同一借据此前已完成；重复提交不再扣夹",
        }
    if ticket.get("status") == "cancelled":
        return {"decision": "suspended", "cause": "cancelled", "slip": slip_id, "reason": "所属案件已结案，借据作废"}

    # Make sure the slip is counted as pending while we evaluate it.
    ticket["status"] = "pending"
    verdict = _classify(env, ticket.get("flow", "in"))
    if verdict["status"] != "feasible":
        ticket["status"] = "suspended"
        cause = verdict["cause"]
        _event(env, "issue-suspended", ticket["group"], slip=slip_id, cause=cause)
        return {
            "decision": "supplement" if cause == "supplement" else "suspended",
            "cause": cause,
            "slip": slip_id,
            "reason": _CAUSE_REASON.get(cause, "无法排出安全次序；原领夹应暂缓发放"),
            "order_that_would_block": verdict["order"],
            "blocking_specs": verdict.get("blocking_specs", []),
            "missing_evidence": verdict.get("missing_evidence", []),
        }

    group_id = ticket["group"]
    if ticket.get("flow", "in") == "out":
        keeper.setdefault("external", {})
        keeper["external"][ticket["spec"]] = int(keeper["external"].get(ticket["spec"], 0)) + int(ticket["count"])
    else:
        group = env["groups"][group_id]
        group.setdefault("held", {})
        group["held"][ticket["spec"]] = int(group["held"].get(ticket["spec"], 0)) + int(ticket["count"])
        keeper.setdefault("held", {})
        keeper["held"][group_id] = int(keeper["held"].get(group_id, 0)) + int(ticket["count"])
        group["slip_id"] = slip_id
    ticket["status"] = "completed"
    ticket["issued_shift"] = int(env["clock"]["shift"])
    _event(env, "issue-completed", group_id, slip=slip_id, spec=ticket["spec"], count=ticket["count"],
           flow=ticket.get("flow", "in"), order=verdict["order"], peak=verdict["peak"])
    return {
        "decision": "issued",
        "slip": slip_id,
        "order": verdict["order"],
        "peak": verdict["peak"],
        "upper_limit": group_bound(env, group_id),
        "reason": "已排出全部组依次拿齐上界并结案的次序；夹已真的发出",
    }


def release(env: Dict[str, Any], group_id: str) -> Dict[str, Any]:
    """Close a case: return all its clips and allow re-deliberation."""
    group = env["groups"].get(group_id)
    if group is None:
        raise ValueError(f"{group_id} 尚未开案")
    if group.get("status") == "released":
        return {"group": group_id, "released": True, "already": True}
    held = dict(group.get("held", {}))
    returned = sum(int(v) for v in held.values())
    keeper = env["clip_keeper"]
    keeper.setdefault("held", {})
    keeper["held"][group_id] = max(0, int(keeper["held"].get(group_id, 0)) - returned)
    group["status"] = "released"
    group["released_at"] = int(env["clock"]["shift"])
    group["held"] = {}
    for slip in keeper.get("tickets", {}).values():
        if slip.get("status") in ("pending", "suspended") and slip.get("group") == group_id:
            slip["status"] = "cancelled"
    verdict = evaluate(env, include_pending=True)
    _event(env, "case-released", group_id, returned=returned, order=verdict["order"], status=verdict["status"])
    return {
        "group": group_id,
        "released": True,
        "returned": held,
        "redeliberated": True,
        "order": verdict["order"],
        "status": verdict["status"],
    }


# --------------------------------------------------------------------------- #
# Evidence: device boots, route versions, synthetic devices
# --------------------------------------------------------------------------- #
def apply_evidence(env: Dict[str, Any], evidence: Any) -> Dict[str, Any]:
    if not isinstance(evidence, dict):
        raise ValueError("证据条目必须是 JSON 对象")
    group_id = evidence.get("group")
    if group_id not in env["machines"]:
        raise ValueError(f"证据指向未知组: {group_id!r}")
    warnings: List[Dict[str, Any]] = []

    if evidence.get("synthetic"):
        _synthetic_takeover(env, group_id, evidence)
        warnings.append({"issue": "synthetic-takeover", "note": "已按合成设备登记实际接班摘要"})

    digest = evidence.get("reader_digest")
    if isinstance(digest, str) and digest:
        current = env.get("routes", {}).get(digest)
        if evidence.get("result") == "pass" and evidence.get("receipt"):
            supplied = evidence.get("topology")
            if current is not None and supplied is not None:
                expected = route_topology(current)
                if [str(x) for x in supplied] != expected:
                    warnings.append({"issue": "route-version-mismatch", "note": "设备组件的走法与在役签单骨架不符",
                                     "expected": expected, "supplied": [str(x) for x in supplied]})
                else:
                    new_route = evidence.get("route")
                    if new_route is not None:
                        analyze_route(new_route)
                        if route_topology(new_route) != expected:
                            raise ValueError("重新生成的走法骨架漂移")
                        env["routes"][digest] = new_route
                        warnings.append({"issue": "route-regenerated", "note": "按在役签单骨架重新生成可读工序表"})
            elif current is None:
                warnings.append({"issue": "no-route-order", "note": "实际接班组件摘要没有在役工序签单，留待补证"})
        elif current is None:
            warnings.append({"issue": "no-route-order", "note": "实际接班组件摘要没有在役工序签单，留待补证"})
        else:
            warnings.append({"issue": "no-takeover-receipt", "note": "设备摘要缺少合格接班回执，不作为证据"})

    current_step = group_step(env, group_id)
    boot = {
        "group": group_id,
        "reader_digest": digest,
        "old_version": bool(evidence.get("old_version")),
        "receipt": evidence.get("receipt"),
        "result": evidence.get("result"),
        "shift": int(env["clock"]["shift"]),
        "step_selected": current_step,
        "note": evidence.get("note", ""),
    }
    env.setdefault("trial_boots", {}).setdefault(group_id, []).append(boot)

    suspended = _resuspend_pending(env)
    _event(env, "evidence-applied", group_id, digest=digest, old_version=bool(evidence.get("old_version")))
    return {
        "group": group_id,
        "warnings": warnings,
        "step_selected": current_step,
        "reader_digest": successor_reader_digest(env["machines"].get(group_id, {})),
        "suspended_slips": suspended,
        "trial_boot": boot,
    }


def _resuspend_pending(env: Dict[str, Any]) -> List[Dict[str, Any]]:
    verdict = evaluate(env, include_pending=True)
    suspended: List[Dict[str, Any]] = []
    if verdict["status"] == "feasible":
        return suspended
    for slip_id, ticket in env["clip_keeper"].get("tickets", {}).items():
        if ticket.get("status") != "pending":
            continue
        ticket["status"] = "suspended"
        cause = "supplement" if verdict["status"] == "awaiting-evidence" else "deadlock"
        suspended.append({"slip": slip_id, "group": ticket.get("group"), "cause": cause})
    return suspended


def _synthetic_takeover(env: Dict[str, Any], group_id: str, evidence: Dict[str, Any]) -> None:
    digest = evidence.get("reader_digest")
    if not isinstance(digest, str) or not digest:
        raise ValueError("合成设备必须给出 reader_digest")
    slot_name = str(evidence.get("slot", "b"))
    generation = _require_int(evidence.get("generation", 6), "generation", minimum=1)
    receipt_id = str(evidence.get("receipt") or f"SYN-{group_id}-{generation}")
    machine = env["machines"][group_id]
    slots = machine.setdefault("slots", {})
    slots[slot_name] = {
        "generation": generation,
        "status": "good",
        "approved": True,
        "order_id": evidence.get("order_id", "SYNTHETIC"),
        "set_digest": f"synthetic:{digest}",
        "file_digests": {READER_PATH: digest},
    }
    machine["active_slot"] = slot_name
    machine.setdefault("receipts", []).append(
        {"receipt_id": receipt_id, "slot": slot_name, "generation": generation, "result": "pass",
         "kind": "synthetic_trial", "signature": "synthetic-signature-ok",
         "note": evidence.get("note", "合成设备试启合格")}
    )


# --------------------------------------------------------------------------- #
# Registration / open
# --------------------------------------------------------------------------- #
def register_step(env: Dict[str, Any], step: str, reader_digest: str, route: Dict[str, Any], *, version: str = "v1") -> Dict[str, Any]:
    if not isinstance(reader_digest, str) or not reader_digest:
        raise ValueError("reader_digest 必须是非空字符串")
    analyze_route(route)
    env.setdefault("routes", {})[reader_digest] = route
    env.setdefault("steps", {})[step] = {"reader_digest": reader_digest, "route_version": version,
                                          "routes": {reader_digest: reader_digest}}
    return env["steps"][step]


def open_case(env: Dict[str, Any], group_id: str, *, held: Optional[Dict[str, int]] = None, note: str = "") -> Dict[str, Any]:
    if group_id not in env["machines"]:
        raise ValueError(f"没有该机器/在办组: {group_id}")
    prev = env["groups"].get(group_id)
    if prev is not None and prev.get("status") != "released":
        return prev
    held = {k: _require_int(v, "已借在手的只数") for k, v in (held or {}).items()}
    record = {"status": "open", "opened_shift": int(env["clock"]["shift"]), "held": held,
              "slip_id": None, "released_at": None, "note": note}
    env["groups"][group_id] = record
    keeper = env["clip_keeper"]
    keeper.setdefault("held", {})
    keeper["held"][group_id] = sum(int(v) for v in held.values())
    _event(env, "case-opened", group_id, held=held)
    return record


# --------------------------------------------------------------------------- #
# Registrar's per-group bound explanation
# --------------------------------------------------------------------------- #
def explain_bound(env: Dict[str, Any], group_id: str) -> Dict[str, Any]:
    machine = env["machines"].get(group_id, {})
    holdings = env["groups"].get(group_id, {}).get("held", {})
    receipt = successor_receipt(machine) if machine else None
    step = group_step(env, group_id)
    out: Dict[str, Any] = {
        "group": group_id,
        "label": machine.get("label", group_id),
        "reader_digest": successor_reader_digest(machine) if machine else None,
        "trial_receipt": receipt.get("receipt_id") if receipt else None,
        "step": step,
        "held": dict(holdings),
        "ignored_preinstalled": nonactive_preinstalled_digests(env, group_id),
        "upper_limit": None,
        "specs": {},
        "error": None,
    }
    if step is None:
        out["error"] = "缺少在役版本的工序签单：实际接班组件摘要没有已签走法，留待补证"
        return out
    route = _step_route(env, step)
    bound = group_bound(env, group_id) or {}
    out["upper_limit"] = bound
    for spec in sorted(bound):
        held = int(holdings.get(spec, 0))
        route_peak, path = peak_path(route, spec)
        out["specs"][spec] = {
            "upper_limit": int(bound[spec]),
            "route_peak": route_peak,
            "held": held,
            "initiating_borrow": path[-1] if path else None,
            "peak_path": path,
            "from_trial_receipt": receipt.get("receipt_id") if receipt else None,
            "underwritten_separately": True,
        }
    out["route_topology"] = route_topology(route)
    return out


# --------------------------------------------------------------------------- #
# Ledger (the on-duty notebook)
# --------------------------------------------------------------------------- #
def ledger(env: Dict[str, Any], *, group: Optional[str] = None) -> Dict[str, Any]:
    keeper = env["clip_keeper"]
    verdict = evaluate(env, include_pending=True)
    held_by_spec: Dict[str, int] = {}
    for group_state in env["groups"].values():
        for spec, count in (group_state.get("held") or {}).items():
            held_by_spec[spec] = held_by_spec.get(spec, 0) + int(count)
    rows: List[Dict[str, Any]] = []
    for gid, state in env["groups"].items():
        if group and gid != group:
            continue
        bound = group_bound(env, gid)
        rows.append({
            "group": gid,
            "label": env["machines"].get(gid, {}).get("label", gid),
            "status": state.get("status"),
            "step": group_step(env, gid),
            "held": dict(state.get("held", {})),
            "upper_limit": bound,
            "awaiting_evidence": bound is None and state.get("status") != "released",
            "slip": state.get("slip_id"),
        })
    tickets = [
        {"slip": slip_id, "group": t["group"], "flow": t.get("flow", "in"), "spec": t["spec"],
         "count": t["count"], "status": t["status"], "shift": t["shift"]}
        for slip_id, t in sorted(keeper.get("tickets", {}).items())
        if not group or t["group"] == group
    ]
    events = [e for e in keeper.get("events", []) if not group or e.get("group") == group]
    return {
        "shift": int(env["clock"]["shift"]),
        "stock": _stock(env),
        "external": dict(keeper.get("external", {})),
        "held_by_spec": held_by_spec,
        "available": {spec: _stock(env).get(spec, 0) - int(keeper.get("external", {}).get(spec, 0)) - held_by_spec.get(spec, 0)
                      for spec in set(_stock(env)) | set(keeper.get("external", {})) | set(held_by_spec)},
        "groups": rows,
        "tickets": tickets,
        "feasibility": {
            "status": verdict["status"],
            "order": verdict["order"],
            "peak": verdict["peak"],
            "blocking_specs": verdict["blocking_specs"],
            "missing_evidence": verdict["missing_evidence"],
        },
        "events": events[-30:],
    }


# --------------------------------------------------------------------------- #
# Environment construction from controller state
# --------------------------------------------------------------------------- #
def _machine_summary(machine: Dict[str, Any]) -> Dict[str, Any]:
    summary = {
        "id": machine.get("id"),
        "label": machine.get("label"),
        "serial": machine.get("serial"),
        "active_slot": machine.get("active_slot"),
        "rollback_slot": machine.get("rollback_slot"),
        "state": machine.get("state"),
        "slots": {},
        "receipts": [dict(r) for r in machine.get("receipts", [])],
        "failures": [dict(f) for f in machine.get("failures", [])],
    }
    for name, slot in (machine.get("slots") or {}).items():
        summary["slots"][name] = {
            "generation": slot.get("generation"),
            "status": slot.get("status"),
            "approved": slot.get("approved"),
            "order_id": slot.get("order_id"),
            "set_digest": slot.get("set_digest"),
            "file_digests": dict(slot.get("file_digests") or {}),
        }
    return summary


JIA_WALK: Dict[str, Any] = {
    "start": "L1",
    "steps": {
        "L1": {"adds": {"S": 3}, "next": ["L2"]},
        "L2": {"adds": {"S": 1}, "next": []},
    },
}

YI_WALK: Dict[str, Any] = {
    "start": "y0",
    "steps": {
        "y0": {"adds": {"S": 1}, "next": ["y1", "yLong"]},
        "y1": {"adds": {}, "next": []},
        "yLong": {"adds": {"S": 1}, "next": ["yend"]},
        "yend": {"adds": {}, "next": []},
    },
}


def build_lending(state: Dict[str, Any], *, stock: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    env: Dict[str, Any] = {
        "schema": "museum-clip-lending/v1",
        "clock": {"shift": int(state.get("clock", {}).get("shift", 0))},
        "machines": {mid: _machine_summary(m) for mid, m in state.get("machines", {}).items()},
        "steps": {},
        "routes": {},
        "groups": {},
        "clip_keeper": {
            "stock": dict(stock or DEFAULT_STOCK),
            "held": {},
            "external": {},
            "tickets": {},
            "events": [],
        },
        "trial_boots": {},
    }
    register_step(env, "甲-walk", GEN6_READER, JIA_WALK, version="v1")
    register_step(env, "乙-walk", GEN5_READER, YI_WALK, version="v1")
    env["groups"]["M1"] = {
        "status": "open",
        "opened_shift": 0,
        "held": {"S": 1},
        "slip_id": "trial:R-M1-0001",
        "released_at": None,
        "note": "甲：凭试启回执 R-M1-0001 已持有 1 只夹，计入总占用上界",
    }
    env["groups"]["M2"] = {
        "status": "open",
        "opened_shift": 0,
        "held": {"S": 1},
        "slip_id": "trial:YI-INITIAL",
        "released_at": None,
        "note": "乙：开案时已借在手 1 只夹",
    }
    env["clip_keeper"]["held"] = {"M1": 1, "M2": 1}
    return env
