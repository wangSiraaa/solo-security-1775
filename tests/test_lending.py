from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from museum_update import controller, lending
from museum_update.store import Store

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "packages" / "gen6"


class LendingEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state")
        self.ctrl = controller.initialize_state(self.store, force=True, package_dir=PACKAGE)
        self.env = lending.build_lending(self.ctrl)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def clone(self):
        return json.loads(json.dumps(self.env))

    # ------------------------------------------------------------------ #
    def test_route_peaks_and_separate_underwriting(self):
        jia = lending.explain_bound(self.env, "M1")
        self.assertEqual(jia["upper_limit"], {"S": 4})
        self.assertIsNone(jia["error"])
        self.assertEqual(jia["specs"]["S"]["initiating_borrow"], "L2")
        self.assertEqual(jia["specs"]["S"]["peak_path"], ["L1", "L2"])
        route = {
            "start": "a",
            "steps": {
                "a": {"adds": {"X": 2}, "next": ["b", "c"]},
                "b": {"adds": {"X": 1}, "next": []},
                "c": {"adds": {"Y": 3}, "next": []},
            },
        }
        peaks = lending.analyze_route(route)
        self.assertEqual(peaks, {"X": 3, "Y": 3})  # different paths, separate peaks

    def test_successor_digest_comes_from_active_approved_good(self):
        self.assertEqual(lending.successor_reader_digest(self.env["machines"]["M1"]), lending.GEN6_READER)
        self.assertEqual(lending.successor_reader_digest(self.env["machines"]["M2"]), lending.GEN5_READER)
        # A preinstalled non-active digest alone must not decide the walk.
        clone = json.loads(json.dumps(self.env["machines"]["M2"]))
        clone["active_slot"] = "a"
        clone["slots"]["b"] = {"generation": 6, "status": "written", "approved": True,
                               "file_digests": {lending.READER_PATH: lending.GEN6_READER}}
        clone["receipts"] = []
        self.assertEqual(lending.successor_reader_digest(clone), lending.GEN5_READER)

    def test_initial_order_must_have_yi_first(self):
        verdict = lending.evaluate(self.env)
        self.assertEqual(verdict["status"], "feasible")
        self.assertEqual(verdict["order"], ["M2", "M1"])
        self.assertEqual(verdict["peak"], {"S": 4})

    def test_jia_extra_request_approved_with_yi_first_order(self):
        verdict = lending.request(self.env, "M1", "S", 1)
        self.assertEqual(verdict["decision"], "approved")
        self.assertEqual(verdict["order"], ["M2", "M1"])
        self.assertEqual(verdict["upper_limit"], {"S": 4})

    def test_request_without_evidence_waits(self):
        env = self.clone()
        env["machines"]["M2"]["slots"]["a"]["file_digests"][lending.READER_PATH] = "sha256:unknown"
        env["groups"]["M2"] = {"status": "open", "held": {"S": 1}, "slip_id": None, "released_at": None}
        verdict = lending.request(env, "M2", "S", 1)
        self.assertEqual(verdict["decision"], "supplement")

    def test_issue_jia_clip_and_full_lifecycle(self):
        pre = lending.request(self.env, "M1", "S", 1)
        issued = lending.issue(self.env, pre["slip"])
        self.assertEqual(issued["decision"], "issued")
        self.assertEqual(self.env["groups"]["M1"]["held"], {"S": 2})
        self.assertEqual(self.env["clip_keeper"]["held"]["M1"], 2)
        rel = lending.release(self.env, "M2")  # 乙 closes first
        self.assertTrue(rel["released"])
        self.assertEqual(rel["order"], ["M1"])
        # 甲's upper limit 4 includes its held 2; still within stock.
        self.assertEqual(lending.group_bound(self.env, "M1"), {"S": 4})
        self.assertEqual(lending.evaluate(self.env)["status"], "feasible")

    def test_duplicate_slip_is_idempotent(self):
        first = lending.request(self.env, "M1", "S", 1)
        lending.issue(self.env, first["slip"])
        again = lending.request(self.env, "M1", "S", 1, slip=first["slip"])
        self.assertTrue(again["idempotent"])
        self.assertEqual(self.env["groups"]["M1"]["held"], {"S": 2})
        self.assertEqual(self.env["clip_keeper"]["held"]["M1"], 2)

    def test_over_limited_request_is_over_allocated_not_stock_shortage(self):
        verdict = lending.request(self.env, "M1", "S", 5)  # held 1 + 5 > stock 4
        self.assertEqual(verdict["decision"], "suspended")
        # Distinguishes cause "over-allocated" rather than a bare stock shortage.
        self.assertEqual(verdict["cause"], "over-allocated")

    def test_old_version_long_route_extra_suspends_pending(self):
        pre = lending.request(self.env, "M2", "S", 1)
        lending.issue(self.env, pre["slip"])  # 乙 now holds 2 on the short branch
        new_route = {
            "start": "y0",
            "steps": {
                "y0": {"adds": {"S": 1}, "next": ["y1", "yLong"]},
                "y1": {"adds": {}, "next": []},
                "yLong": {"adds": {"S": 1}, "next": ["yend"]},
                "yend": {"adds": {"S": 1}, "next": []},  # +1 on the long tail
            },
        }
        ev = lending.apply_evidence(self.env, {
            "group": "M2",
            "reader_digest": lending.GEN5_READER,
            "result": "pass",
            "receipt": "R-M2-old",
            "old_version": True,
            "topology": lending.route_topology(lending.YI_WALK),
            "route": new_route,
        })
        self.assertTrue(any(w["issue"] == "route-regenerated" for w in ev["warnings"]))
        self.assertEqual(lending.group_bound(self.env, "M2"), {"S": 3})
        # A pending extra for 甲, recorded before this regeneration, is now unsafe.
        pending = lending.request(self.env, "M1", "S", 1)
        self.assertEqual(pending["decision"], "suspended")
        self.assertEqual(pending["cause"], "deadlock")

    def test_external_out_transfer_with_old_bridge_suspends(self):
        verdict = lending.request(self.env, "M1", "S", 1, flow="out", slip="existing-out")
        self.assertEqual(verdict["decision"], "suspended")
        self.assertNotEqual(verdict["decision"], "approved")

    def test_route_topology_mismatch_is_flagged(self):
        ev = lending.apply_evidence(self.env, {
            "group": "M2",
            "reader_digest": lending.GEN5_READER,
            "result": "pass",
            "receipt": "R-M2-old",
            "old_version": True,
            "topology": ["S>toggle"],
        })
        self.assertTrue(any(w["issue"] == "route-version-mismatch" for w in ev["warnings"]))

    def test_genuine_stock_shortage_is_distinguished(self):
        env = self.clone()
        env["clip_keeper"]["stock"] = {"S": 3}  # less than 甲's bound 4
        verdict = lending.request(env, "M1", "S", 1)
        self.assertEqual(verdict["cause"], "stock-shortage")

    def test_suspended_slip_becomes_issuable_after_release(self):
        pre = lending.request(self.env, "M2", "S", 1)
        lending.issue(self.env, pre["slip"])  # 乙 held 2
        new_route = {
            "start": "y0",
            "steps": {
                "y0": {"adds": {"S": 1}, "next": ["y1", "yLong"]},
                "y1": {"adds": {}, "next": []},
                "yLong": {"adds": {"S": 1}, "next": ["yend"]},
                "yend": {"adds": {"S": 1}, "next": []},
            },
        }
        lending.apply_evidence(self.env, {
            "group": "M2", "reader_digest": lending.GEN5_READER, "result": "pass",
            "receipt": "R-M2-old", "old_version": True,
            "topology": lending.route_topology(lending.YI_WALK), "route": new_route,
        })
        m1 = lending.request(self.env, "M1", "S", 1)
        suspended = lending.issue(self.env, m1["slip"])
        self.assertEqual(suspended["decision"], "suspended")
        lending.release(self.env, "M2")  # free the pressure
        recovered = lending.issue(self.env, m1["slip"])
        self.assertEqual(recovered["decision"], "issued")
        self.assertEqual(self.env["groups"]["M1"]["held"], {"S": 2})

    def test_synthetic_two_specs_branch_case(self):
        env = self.clone()
        two = {
            "start": "s0",
            "steps": {
                "s0": {"adds": {"A": 1, "B": 1}, "next": ["sA", "sB"]},
                "sA": {"adds": {"A": 2}, "next": []},
                "sB": {"adds": {"B": 2}, "next": []},
            },
        }
        digest = "sha256:synthetic-device"
        lending.register_step(env, "合成-walk", digest, two)
        # Two specs need their own stock; put the synthetic device in a new group.
        env["clip_keeper"]["stock"].update({"A": 3, "B": 3})
        env["machines"]["M3"] = {"id": "M3", "label": "丙机", "active_slot": "a", "slots": {}, "receipts": []}
        ev = lending.apply_evidence(env, {
            "group": "M3", "synthetic": True, "reader_digest": digest, "receipt": "SYN-M3",
            "slot": "b", "generation": 6, "result": "pass", "topology": lending.route_topology(two),
        })
        self.assertTrue(any(w["issue"] == "synthetic-takeover" for w in ev["warnings"]))
        lending.open_case(env, "M3", held={"A": 1, "B": 1})
        self.assertEqual(lending.group_bound(env, "M3"), {"A": 3, "B": 3})
        explain = lending.explain_bound(env, "M3")
        self.assertEqual(explain["specs"]["A"]["peak_path"], ["s0", "sA"])
        self.assertEqual(explain["specs"]["B"]["peak_path"], ["s0", "sB"])


if __name__ == "__main__":
    unittest.main()
