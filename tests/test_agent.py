import json, os, shutil, subprocess, sys, tempfile, unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
import llm
import agent
from agent import parse_answers, solve

ROOT = Path(__file__).resolve().parents[1]


def folder(name="inputs", side="Left"):
    path = Path(tempfile.mkdtemp()) / name
    shutil.copytree(ROOT / ("inputs_conflict" if side.lower() == "right" else "inputs"), path)
    return path


class TestAgent(unittest.TestCase):
    def test_unknown_answers_give_a_range(self):
        prompt = agent._help_prompt()
        self.assertIn("surgery pre-authorisation request", prompt)
        self.assertIn("physiotherapy reimbursement note", prompt)
        self.assertIn('"Insurer1"|"Insurer2"', prompt)
        tmp_plans = Path(tempfile.mkdtemp()) / "plans.json"
        tmp_plans.write_text(json.dumps({
            "disclaimer": "INVENTED TEST TERMS",
            "plans": {
                "AlphaCover": {"plan_id": "A", "members": {"Priya Sen": "primary"}, "annual_deductible_per_member": "0", "insurer_share": "0.8"},
                "BetaCover": {"plan_id": "B", "members": {"Priya Sen": "dependent"}, "annual_deductible_per_member": "0", "insurer_share": "0.8"},
            },
        }), encoding="utf-8")
        self.assertIn('"AlphaCover"|"BetaCover"', agent._help_prompt(tmp_plans))
        s = solve(folder(), offline=True, auto_unknown=True)
        self.assertTrue(s["done"])
        totals = [x["result"]["totals"]["patient"] for x in s["analysis"]["scenarios"]]
        self.assertEqual((min(totals), max(totals)), (Decimal("9500"), Decimal("142500")))

    def test_answers_collapse_to_one_scenario(self):
        preset = {"cob_method": "standard", "cut_29881": "False", "opd_physio_covered": "True", "order": "textbook"}
        s = solve(folder(), offline=True, preset=preset)
        self.assertEqual(len(s["analysis"]["scenarios"]), 1)
        self.assertIn("Rs 9,500", s["files"]["summary.md"])

    def test_conflicting_knee_stops_before_any_letter(self):
        s = solve(folder("inputs_conflict", "Right"), offline=True, auto_unknown=True)
        self.assertIn("side conflict", s["stopped"])
        self.assertNotIn("files", s)

    def test_early_finish_is_refused(self):
        s = solve(folder(), offline=True, planner=lambda *_: {"tool": "finish"})
        self.assertIn("failed twice", s["stopped"])

    def test_unknown_tool_stops(self):
        s = solve(folder(), offline=True, planner=lambda *_: {"tool": "delete_everything"})
        self.assertIn("failed twice", s["stopped"])

    def test_non_consecutive_planner_errors_do_not_stop(self):
        calls = iter([RuntimeError("503"), {"tool": "read_input"}, RuntimeError("503"), {"tool": "finish"}, {"tool": "finish"}])

        def flaky(s, trace):
            nxt = next(calls)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt

        s = solve(folder(), offline=True, planner=flaky)
        self.assertEqual([h["action"] for h in s["trace"]], ["planner", "read_input", "planner", "finish", "finish"])
        self.assertIn("finish failed twice", s["stopped"])

    def test_invalid_answer_flags_fail_loudly(self):
        with self.assertRaises(ValueError):
            parse_answers(["cob_method"])
        with self.assertRaises(ValueError):
            parse_answers(["typo=standard"])
        with self.assertRaises(ValueError):
            parse_answers(["cob_method=bogus"])
        self.assertEqual(parse_answers(["cob_method=unknown"]), {"cob_method": "unknown"})
        s = solve(folder(), offline=True, preset={"cob_method": "bogus"})
        self.assertIn("failed twice", s["stopped"])
        proc = subprocess.run([sys.executable, "agent.py", "--offline", "--answer", "cob_method"], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("expected item=value", proc.stderr)

    def test_draft_letter_rejects_stale_analysis(self):
        moves = iter([
            {"tool": "read_input"},
            {"tool": "sensitivity"},
            {"tool": "ask_user", "args": {"item": "cob_method"}},
            {"tool": "draft_letter"},
            {"tool": "draft_letter"},
        ])
        s = solve(folder(), offline=True, preset={"cob_method": "standard"}, planner=lambda *_: next(moves))
        self.assertIn("draft_letter failed twice", s["stopped"])

    def test_cache_keys_include_model_and_replay_runs_without_api_key(self):
        data_dir = folder()
        tmp_cache = Path(tempfile.mkdtemp()) / "cache"

        class FakeReply:
            def __init__(self, payload):
                self._payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": json.dumps(self._payload)}]}}]}

        facts_json = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "extraction.json").read_text(encoding="utf-8"))
        facts_json.pop("_note", None)
        with patch.object(llm, "CACHE", tmp_cache):
            with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "MODEL": "model-a"}, clear=False):
                with patch.object(llm.requests, "post", side_effect=[FakeReply({"ok": 1}), FakeReply({"ok": 999})]) as post_mock:
                    first = llm.ask_json("ping")
                    second = llm.ask_json("ping")
                    self.assertEqual(first, {"ok": 1})
                    self.assertEqual(second, first)
                    self.assertEqual(post_mock.call_count, 1)
                    saved = json.loads(next(tmp_cache.glob("*.json")).read_text(encoding="utf-8"))
                    self.assertEqual(second, saved)
                with patch.dict(os.environ, {"MODEL": "model-b"}, clear=False):
                    with patch.object(llm.requests, "post", return_value=FakeReply({"ok": 2})) as post_mock2:
                        self.assertEqual(llm.ask_json("ping"), {"ok": 2})
                        self.assertEqual(post_mock2.call_count, 1)

            tmp_cache2 = Path(tempfile.mkdtemp()) / "cache2"
            with patch.object(llm, "CACHE", tmp_cache2):
                def live_reply(*args, **kwargs):
                    parts = kwargs["json"]["contents"][0]["parts"]
                    prompt = parts[0]["text"]
                    if len(parts) == 5:
                        return FakeReply(facts_json)
                    if len(parts) == 2:
                        if "invoice image" in prompt:
                            return FakeReply({
                                "patient": "Priya Sen", "service_from": "2026-09-07", "total": "Rs 30,000",
                                "lines": [{"amount": "3,000"}, {"amount": "27,000"}],
                            })
                        return FakeReply({
                            "patient": "Aarav Sen", "side": "Left knee", "planned_date": "2026-12-18",
                            "total": "Rs 4,50,000",
                            "lines": [{"cpt": "CPT 29888", "amount": "350000"}, {"cpt": "29881", "amount": "1,00,000"}],
                        })
                    history = json.loads(prompt.split("\nHistory:\n", 1)[1])
                    return FakeReply(self._planner_from_history(history))

                with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "MODEL": "model-a"}, clear=False):
                    with patch.object(llm.requests, "post", side_effect=live_reply):
                        live = solve(data_dir, offline=False, replay=False, auto_unknown=True)
                        self.assertTrue(live["done"])

                with patch.object(llm, "_load_dotenv"), patch.dict(os.environ, {}, clear=True):
                    replayed = solve(data_dir, offline=False, replay=True, auto_unknown=True)
                    self.assertTrue(replayed["done"])
                    self.assertEqual(replayed["trace"], live["trace"])

                    branched = solve(data_dir, offline=False, replay=True, preset={"cob_method": "standard"}, auto_unknown=True)
                    self.assertTrue(branched["done"])
                    self.assertTrue(branched["fallback_planner"])
                    self.assertNotIn("planner", branched["trace"][0])
                    self.assertTrue(all(
                        h.get("planner") == "rule-based fallback (unrecorded replay state)"
                        for h in branched["trace"][3:]
                    ))
                    self.assertIn("rule-based fallback", branched["files"]["summary.md"])
                    self.assertEqual(branched["files"]["summary.md"].count("INVENTED"), 1)

                # Missing extraction/image cache and non-CacheMiss planner errors must NOT fall back.
                for p in sorted(tmp_cache2.glob("*.json")):
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if not (isinstance(data, dict) and data.get("tool") == "read_input"):
                        p.unlink()
                with patch.object(llm, "_load_dotenv"), patch.dict(os.environ, {}, clear=True):
                    missing_ext = solve(data_dir, offline=False, replay=True, auto_unknown=True)
                    self.assertFalse(missing_ext.get("fallback_planner"))
                    self.assertIn("read_input:", missing_ext["stopped"])
                    empty_miss = solve(data_dir, offline=False, replay=True, planner=lambda *_: (_ for _ in ()).throw(llm.CacheMiss("empty")))
                    self.assertFalse(empty_miss.get("fallback_planner"))
                    self.assertIn("planner failed twice", empty_miss["stopped"])

                def non_cache_error(*_):
                    raise RuntimeError("503")

                non_miss = solve(data_dir, offline=False, replay=True, planner=non_cache_error)
                self.assertFalse(non_miss.get("fallback_planner"))
                self.assertIn("planner failed twice", non_miss["stopped"])

    def _planner_from_history(self, history):
        actions = [h["action"] for h in history if not str(h["result"]).startswith("ERROR:")]
        if "read_input" not in actions:
            return {"tool": "read_input", "args": {}, "reason": "need facts"}
        if "sensitivity" not in actions:
            return {"tool": "sensitivity", "args": {}, "reason": "check assumptions"}
        asked = [h["result"].split(" = ")[0] for h in history if h["action"] == "ask_user"]
        for item in ("cob_method", "cut_29881", "opd_physio_covered", "order"):
            if item not in asked:
                return {"tool": "ask_user", "args": {"item": item}, "reason": "ask open item"}
        if "draft_letter" not in actions:
            return {"tool": "draft_letter", "args": {}, "reason": "draft outputs"}
        if "check_letter" not in actions:
            return {"tool": "check_letter", "args": {}, "reason": "verify figures"}
        return {"tool": "finish", "args": {}, "reason": "done"}
