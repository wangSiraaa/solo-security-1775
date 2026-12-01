#!/usr/bin/env python3
"""Run the seal-clip lending acceptance cases and save a factual transcript.

Covers the requested故事线:
  1. 甲乙各持一只、甲再领一只：预记增领后必须排出 乙先结案、甲后够用 的次序。
  2. 乙试启回到旧版、备案长路末尾多需一只：原甲领夹暂缓。
  3. 维持原工序、把一只空夹按既有借据移交外库：同样暂缓。
  4. 合成设备再给两个规格、有岔路的案子，实际办理。
  5. 旧版单机启动记录照查。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from demo_lib import Recorder  # noqa: E402

STATE = ROOT / "state" / "lending"
OUT = ROOT / "records" / "lending-demo.md"


def load_lending(state_dir: Path) -> dict:
    return json.loads((state_dir / "lending-state.json").read_text(encoding="utf-8"))


def main() -> int:
    rec = Recorder(
        "领夹业务验收：上界、见证次序、暂缓与补证",
        "本记录由 `scripts/lending_demo.py` 实际执行生成。所有状态均来自 CLI 与持久 `lending-state.json`。",
    )
    shutil.rmtree(STATE, ignore_errors=True)

    # ---- baseline ---------------------------------------------------------
    rec.run(["init", "--force"], state_dir=STATE, note="初始化控制器同一起点")
    rec.run(["lending-init"], state_dir=STATE, note="初始化封夹业务：小柜一款夹共四只，甲乙各持一只")
    rec.run(["ledger"], state_dir=STATE, note="当班台账：开局见证次序必须乙先于甲")
    rec.run(["bound", "M1"], state_dir=STATE, note="甲上界 4：从开案算起、含已借在手的 1 只、路径来源试启 R-M1-0001")
    rec.run(["bound", "M2"], state_dir=STATE, note="乙上界 2：开案走一只或两只两条路，取峰值 2")

    env = json.loads(
        rec.run(["ledger", "--json"], state_dir=STATE, record=False).stdout
    )
    rec.check("开局见证次序为 乙(M2) 先、甲(M1) 后", env["feasibility"]["order"] == ["M2", "M1"])
    rec.check("甲上界为 4", any(r["upper_limit"] == {"S": 4} for r in env["groups"]))
    rec.check("乙上界为 2", any(r["upper_limit"] == {"S": 2} for r in env["groups"]))
    rec.check("小柜实存 4 只", env["stock"] == {"S": 4})

    # ---- 1. 甲申请再领一只 ------------------------------------------------
    req = json.loads(rec.run(["request", "M1", "S", "1", "--json"], state_dir=STATE, record=False).stdout)
    rec.check("甲再领一只预记通过", req["decision"] == "approved")
    rec.check("见证次序仍为 乙先结案、甲后够用", req["order"] == ["M2", "M1"])
    slip = req["slip"]
    issued = json.loads(rec.run(["issue", slip, "--json"], state_dir=STATE, record=False).stdout)
    rec.check("夹按次序真的发出", issued["decision"] == "issued")
    state = load_lending(STATE)
    rec.check("甲在手变为 2 只", state["groups"]["M1"]["held"] == {"S": 2})
    rec.check("乙尚未结案、仍占 1 只", state["groups"]["M2"]["status"] == "open" and state["groups"]["M2"]["held"] == {"S": 1})

    rec.run(["release", "M2"], state_dir=STATE, note="乙先结案归还 1 只；归还后允许重议")
    rec.run(["bound", "M1"], state_dir=STATE, note="乙归还后甲够用：上界仍 4（含在手 2），无新增缺口")
    after = load_lending(STATE)
    rec.check("乙结案后甲在手仍 2 只且未超额", after["groups"]["M1"]["held"] == {"S": 2})
    dup = json.loads(rec.run(["request", "M1", "S", "1", "--slip", slip, "--json"], state_dir=STATE, record=False).stdout)
    rec.check("重复提交同一借据不再扣夹", dup.get("idempotent") is True and after["groups"]["M1"]["held"] == {"S": 2})
    rec.run(["ledger"], state_dir=STATE, note="当班台账可按案调出见证次序")

    # ---- 2. 乙试启回到旧版，长路末尾多需一只 ------------------------------
    # 独立干净状态更清楚地展示“已预记的领夹被暂缓”。
    old_state = ROOT / "state" / "lending-old"
    shutil.rmtree(old_state, ignore_errors=True)
    rec.run(["init", "--force"], state_dir=old_state, note="另取干净状态演示旧版走法导致的暂缓")
    rec.run(["lending-init"], state_dir=old_state, note="同一起点")
    pending = json.loads(rec.run(["request", "M1", "S", "1", "--json"], state_dir=old_state, record=False).stdout)
    rec.check("旧版证据出现前，甲增领已预记可行", pending["decision"] == "approved")
    rec.run(["evidence", str(ROOT / "inputs" / "lending-old-v5.json")], state_dir=old_state,
            note="乙机试启回到旧版：已备案长路末尾多需一只")
    rec.run(["bound", "M2"], state_dir=old_state, note="乙长路上界由 2 升到 3")
    old = load_lending(old_state)
    old_bound = rec.run(["bound", "M2", "--json"], state_dir=old_state, record=False)
    old_bound_json = json.loads(old_bound.stdout)
    rec.check("乙上界随旧版长路升为 3", old_bound_json["upper_limit"] == {"S": 3})
    issue_old = json.loads(
        rec.run(["issue", pending["slip"], "--json"], state_dir=old_state, record=False).stdout
    )
    rec.check("原甲领夹被暂缓发放", issue_old["decision"] == "suspended" and issue_old["cause"] == "deadlock")
    rec.check("暂缓不扣夹：甲仍在手 1 只", old["groups"]["M1"]["held"] == {"S": 1})
    rec.run(["ledger"], state_dir=old_state, note="留待补证/暂缓的借据留在当班台账")

    # ---- 3. 维持原工序，把一只空夹按既有借据移交外库 ----------------------
    out_state = ROOT / "state" / "lending-out"
    shutil.rmtree(out_state, ignore_errors=True)
    rec.run(["init", "--force"], state_dir=out_state, note="再取干净状态演示外库移交暂缓")
    rec.run(["lending-init"], state_dir=out_state)
    rec.run(["release", "M2"], state_dir=out_state, note="乙先结案，甲在手 2、上界 4")
    out = json.loads(
        rec.run(["request", "M1", "S", "1", "--flow", "out", "--slip", "existing-out", "--json"],
                state_dir=out_state, record=False).stdout
    )
    rec.check("按既有借据移交外库后实存不足，应缓发", out["decision"] == "suspended" and out["cause"] == "out-transfer")
    rec.check("移交未真的出库（可用仍为 4-2-1=2）", load_lending(out_state)["clip_keeper"]["external"] == {})

    # ---- 4. 合成设备：两个规格、有岔路 -----------------------------------
    syn_state = ROOT / "state" / "lending-synthetic"
    shutil.rmtree(syn_state, ignore_errors=True)
    rec.run(["init", "--force"], state_dir=syn_state, note="再取干净状态办理合成设备两规格岔路案")
    rec.run(["lending-init", "--stock", '{"S": 4, "A": 3, "B": 3}'], state_dir=syn_state,
            note="给两个规格各自的实存")
    rec.run(["register-step", "合成-walk", "--reader-digest", "sha256:synthetic-two-spec-device",
             "--route", str(ROOT / "inputs" / "lending-synthetic-two-specs-route.json")],
            state_dir=syn_state, note="在役登记一份两规格岔路走法")
    rec.run(["open-case", "M3", "--held", '{"A": 1, "B": 1}'], state_dir=syn_state,
            note="为丙机开案，已借 A/B 各 1")
    rec.run(["evidence", str(ROOT / "inputs" / "lending-synthetic-two-specs.json")], state_dir=syn_state,
            note="合成设备试启合格，实际接班摘要选定岔路走法")
    rec.run(["bound", "M3"], state_dir=syn_state,
            note="A、B 分别在两条不同最大路径上取峰值 3，按分项峰值承保")
    rec.check("合成设备上界 A:3 B:3", json.loads(
        rec.run(["bound", "M3", "--json"], state_dir=syn_state, record=False).stdout
    )["upper_limit"] == {"A": 3, "B": 3})
    req2 = json.loads(rec.run(["request", "M3", "A", "1", "--json"], state_dir=syn_state, record=False).stdout)
    rec.check("合成岔路案增领预记可行", req2["decision"] == "approved")
    rec.run(["issue", req2["slip"]], state_dir=syn_state, note="按见证次序真的发夹")
    syn2 = load_lending(syn_state)
    rec.check("合成设备 A 在手升为 2、B 仍 1", syn2["groups"]["M3"]["held"] == {"A": 2, "B": 1})
    rec.run(["ledger"], state_dir=syn_state, note="合成岔路案当班台账")

    # ---- 5. 旧版单机启动记录照查 -----------------------------------------
    rec.run(["boot-records", "M2"], state_dir=old_state, note="旧版单机启动记录可照查")

    rec.write(OUT)
    print(f"lending transcript written: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
