import shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import json
import intake
from intake import extract, validate, to_claims
from make_inputs import make

ROOT = Path(__file__).resolve().parents[1]


class TestIntake(unittest.TestCase):
    def _sample_copy(self, name="inputs", conflict=False):
        dest = Path(tempfile.mkdtemp()) / name
        shutil.copytree(ROOT / ("inputs_conflict" if conflict else "inputs"), dest)
        return dest

    def run_case(self, name, side):
        folder = self._sample_copy(name, conflict=(side.lower() == "right"))
        facts = extract(folder, offline=True)
        return facts, validate(facts, folder)

    def test_offline_uses_file_hashes_not_folder_name_and_refuses_custom_files(self):
        # Conflict files copied into an ordinary folder name must still load the conflict fixture.
        conflict_in_plain_dir = self._sample_copy("plain_folder", conflict=True)
        self.assertEqual(extract(conflict_in_plain_dir, offline=True)["estimate"]["side"]["value"], "right")

        # Valid files copied into a folder named 'inputs_conflict' must still load the valid fixture.
        clean_in_conflict_name = self._sample_copy("inputs_conflict", conflict=False)
        self.assertEqual(extract(clean_in_conflict_name, offline=True)["estimate"]["side"]["value"], "left")

        # Any edited or newly generated non-bundled file must be refused by --offline.
        custom = Path(tempfile.mkdtemp()) / "custom"
        make(custom, side="Left")
        (custom / "user_query.txt").write_text("Edited query outside bundled sample", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            extract(custom, offline=True)
        self.assertIn("bundled sample", str(ctx.exception))

    def test_clean_inputs_pass(self):
        facts, problems = self.run_case("inputs", "Left")
        self.assertEqual(problems, [])
        claims = to_claims(facts)
        self.assertEqual([(c["claim_id"], c["member"]) for c in claims], [("pt", "Priya Sen"), ("surgery", "Aarav Sen")])
        self.assertEqual([i["cpt"] for i in claims[0]["items"]], ["97161", "97110"])

    def test_wrong_knee_is_caught(self):
        _, problems = self.run_case("inputs_conflict", "Right")
        self.assertTrue(any("side conflict" in p for p in problems))

    def test_invented_snippet_is_caught(self):
        folder = self._sample_copy("inputs")
        facts = extract(folder, offline=True)
        facts["mri"]["findings"][0]["snippet"] = "failed six months of physiotherapy"
        self.assertTrue(any("not found" in p for p in validate(facts, folder)))
        bad_hist = extract(folder, offline=True)
        bad_hist["mri"]["history"]["snippet"] = "car accident"
        self.assertTrue(any("not found in the PDF" in p for p in validate(bad_hist, folder)))
        bad_q = extract(folder, offline=True)
        bad_q["query"]["questions"][0]["snippet"] = "what is my deductible?"
        self.assertTrue(any("question snippet" in p for p in validate(bad_q, folder)))

    def test_amount_snippet_digits_must_match_value(self):
        folder = self._sample_copy("inputs")
        bad_total = extract(folder, offline=True)
        bad_total["estimate"]["total"]["snippet"] = "TOTAL Rs 45000"
        self.assertTrue(any("total snippet does not match amount" in p for p in validate(bad_total, folder)))

        bad_line = extract(folder, offline=True)
        bad_line["invoice"]["lines"][0]["snippet"] = "Physical Therapy Evaluation (1) Rs 300"
        self.assertTrue(any("line 1 snippet does not match amount" in p for p in validate(bad_line, folder)))

        bad_date = extract(folder, offline=True)
        bad_date["invoice"]["service_from"]["value"] = "2026-09-07 to 2026-10-30"
        self.assertTrue(any("service_from must be YYYY-MM-DD" in p for p in validate(bad_date, folder)))

    def test_patient_speaker_side_findings_and_image_snippet_checks(self):
        folder = self._sample_copy("inputs")
        bad_patient = extract(folder, offline=True)
        bad_patient["invoice"]["patient"]["value"] = "Priya"
        bad_patient["query"]["speaker"]["value"] = "Aarav"
        probs = validate(bad_patient, folder)
        self.assertTrue(any("invoice: unexpected patient" in p for p in probs))
        self.assertTrue(any("query speaker" in p for p in probs))

        bad_side = extract(folder, offline=True)
        bad_side["mri"]["side"]["value"] = ""
        bad_side["estimate"]["side"]["value"] = ""
        self.assertTrue(any("left" in p and "right" in p for p in validate(bad_side, folder)))

        bad_finding = extract(folder, offline=True)
        bad_finding["mri"]["findings"] = [{"value": "MCL sprain", "snippet": "medial meniscus tear"}]
        self.assertTrue(any("unsupported finding" in p for p in validate(bad_finding, folder)))

        bad_snippet = extract(folder, offline=True)
        bad_snippet["invoice"]["lines"][0]["snippet"] = ""
        bad_snippet["estimate"]["lines"][0]["cpt"] = "99999"
        probs2 = validate(bad_snippet, folder)
        self.assertTrue(any("missing snippet on a line item" in p for p in probs2))
        self.assertTrue(any("unexpected CPT" in p and "needs human review" in p for p in probs2))

        bad_pt = extract(folder, offline=True)
        bad_pt["invoice"]["lines"][0]["description"] = "Chiropractic adjustment"
        self.assertTrue(any("needs human review" in p for p in validate(bad_pt, folder)))

    def test_speaker_direct_inferred_and_ambiguous_cases(self):
        # 1. Directly stated speaker in transcript passes.
        folder = self._sample_copy("inputs")
        facts = extract(folder, offline=True)
        (folder / "user_query.txt").write_text(
            "Hi, I am Aarav and Priya has physiotherapy bills. Which plan pays first?", encoding="utf-8"
        )
        facts["query"]["speaker"]["snippet"] = "I am Aarav"
        facts["query"]["questions"] = [{"value": "Which plan pays first?", "snippet": "Which plan pays first?"}]
        self.assertEqual(validate(facts, folder), [])

        # 2. Valid inferred speaker (not named in transcript, first-person surgery + other member named + matches MRI/estimate).
        inferred_folder = self._sample_copy("inputs")
        inferred_facts = extract(inferred_folder, offline=True)
        self.assertEqual(validate(inferred_facts, inferred_folder), [])

        # 3a. Ambiguous: does not name the other member (only first-person knee surgery).
        ambig1 = self._sample_copy("inputs")
        f1 = extract(ambig1, offline=True)
        (ambig1 / "user_query.txt").write_text("I need to get my knee operated on soon.", encoding="utf-8")
        f1["query"]["questions"] = [{"value": "Knee?", "snippet": "I need to get my knee operated on soon."}]
        self.assertTrue(any("not grounded" in p for p in validate(f1, ambig1)))

        # 3b. Ambiguous/wrong member: claims Priya Sen when Priya is the named third party and MRI is Aarav Sen.
        ambig2 = self._sample_copy("inputs")
        f2 = extract(ambig2, offline=True)
        (ambig2 / "user_query.txt").write_text(
            "I need to get my knee operated on soon, and someone needs physiotherapy bills.", encoding="utf-8"
        )
        f2["query"]["speaker"] = {"value": "Priya Sen", "snippet": "I need to get my knee operated on soon"}
        f2["query"]["questions"] = [{"value": "Knee?", "snippet": "I need to get my knee operated on soon"}]
        self.assertTrue(any("not grounded" in p for p in validate(f2, ambig2)))

        # 3c. No first-person surgery phrasing when unstated speaker is omitted.
        ambig3 = self._sample_copy("inputs")
        f3 = extract(ambig3, offline=True)
        (ambig3 / "user_query.txt").write_text("Priya has physical therapy bills to claim.", encoding="utf-8")
        f3["query"]["speaker"]["snippet"] = "Priya has physical therapy bills"
        f3["query"]["questions"] = [{"value": "PT?", "snippet": "Priya has physical therapy bills"}]
        self.assertTrue(any("not grounded" in p for p in validate(f3, ambig3)))

    def test_extract_retries_on_json_error_and_validation_fail_but_stops_on_conflict(self):
        folder = self._sample_copy("inputs")
        good = extract(folder, offline=True)

        def reply_for(main_replies, inv=None, est=None):
            it = iter(main_replies)
            inv = inv or {"patient": "Priya Sen", "service_from": "2026-09-07", "total": "Rs 30,000",
                          "lines": [{"amount": "3,000"}, {"amount": "27,000"}]}
            est = est or {"patient": "Aarav Sen", "side": "Left knee", "planned_date": "2026-12-18",
                          "total": "Rs 4,50,000",
                          "lines": [{"cpt": "CPT 29888", "amount": "350000"}, {"cpt": "29881", "amount": "Rs 1,00,000"}]}

            def fake(prompt, files=(), replay=False):
                if len(files) == 1:
                    return inv if Path(files[0]).name == intake.FILES[0] else est
                nxt = next(it)
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt
            return fake

        bad_snip = json.loads(json.dumps(good))
        bad_snip["mri"]["findings"][0]["snippet"] = "NOT IN PDF"
        with patch.object(intake, "ask_json", side_effect=reply_for([json.JSONDecodeError("bad", "x", 0), bad_snip])) as mock_llm:
            out = extract(folder, offline=False)
            self.assertEqual(sum(1 for c in mock_llm.call_args_list if len(c.args[1]) == 4), 2)
            self.assertEqual(out["mri"]["findings"][0]["snippet"], "NOT IN PDF")

        with patch.object(intake, "ask_json", side_effect=reply_for([bad_snip, good])) as mock_llm:
            out = extract(folder, offline=False)
            self.assertEqual(sum(1 for c in mock_llm.call_args_list if len(c.args[1]) == 4), 2)
            self.assertEqual(validate(out, folder), [])

        conflict_folder = self._sample_copy("inputs_conflict", conflict=True)
        conflict = extract(conflict_folder, offline=True)
        with patch.object(intake, "ask_json", side_effect=reply_for([conflict])) as mock_llm:
            extract(conflict_folder, offline=False)
            self.assertEqual(sum(1 for c in mock_llm.call_args_list if len(c.args[1]) == 4), 1)

    def test_second_isolated_read_match_mismatch_and_no_retry(self):
        folder = self._sample_copy("inputs")
        good = extract(folder, offline=True)
        norm_inv = {"patient": "  PRIYA SEN ", "service_from": "2026-09-07", "total": "Rs 30,000",
                    "lines": [{"amount": "Rs 27,000"}, {"amount": "3,000"}]}
        norm_est = {"patient": "Aarav Sen", "side": "LEFT KNEE", "planned_date": "2026-12-18",
                    "total": "Rs 4,50,000",
                    "lines": [{"cpt": "CPT 29881", "amount": "1,00,000"}, {"cpt": "29888", "amount": "Rs 3,50,000"}]}

        with patch.object(intake, "ask_json", side_effect=[good, norm_inv, norm_est]) as mock_llm:
            out = extract(folder, offline=False)
            self.assertEqual(validate(out, folder), [])
            iso_calls = mock_llm.call_args_list[1:]
            self.assertEqual([len(c.args[1]) for c in iso_calls], [1, 1])
            self.assertNotIn("Aarav", iso_calls[0].args[0])
            self.assertNotIn("350000", iso_calls[1].args[0])

        # Non-amount mismatch stops with zero numeric re-reads and never retries until agreement.
        bad_non_amt = {**norm_est, "side": "",
                       "lines": [{"cpt": "29888", "amount": "350000"}, {"cpt": "29882", "amount": "100000"}]}
        with patch.object(intake, "ask_json", side_effect=[good, norm_inv, bad_non_amt]) as mock_llm:
            out = extract(folder, offline=False)
            self.assertEqual(mock_llm.call_count, 3)
            probs = validate(out, folder)
            self.assertTrue(any("estimate.side" in p for p in probs))
            self.assertTrue(any("estimate.line_cpts_and_amounts" in p for p in probs))

        # Amount mismatch runs one targeted numeric re-read per image; if still wrong, fails strictly.
        bad_est = {**norm_est, "total": "Rs 4,40,000"}
        bad_inv = {**norm_inv, "total": "Rs 31,000"}
        bad_num = {"lines": [{"amount": "3000"}, {"amount": "27000"}], "total": "31000"}
        with patch.object(intake, "ask_json", side_effect=[good, bad_inv, bad_est, bad_num, None]) as mock_llm:
            out = extract(folder, offline=False)
            self.assertEqual(mock_llm.call_count, 5)
            probs = validate(out, folder)
            self.assertTrue(any("invoice.total" in p for p in probs))
            self.assertTrue(any("estimate.total" in p for p in probs))

    def test_targeted_numeric_reread_fixes_100005_without_hiding_knee_conflict(self):
        conflict_folder = self._sample_copy("inputs_conflict", conflict=True)
        bad_conflict = extract(conflict_folder, offline=True)
        bad_conflict["estimate"]["lines"][1]["amount"] = "100005"
        inv_ok = {"patient": "Priya Sen", "service_from": "2026-09-07", "total": "Rs 30000",
                  "lines": [{"amount": "3000"}, {"amount": "27000"}]}
        est_ok = {"patient": "Aarav Sen", "side": "Right knee", "planned_date": "2026-12-18",
                  "total": "Rs 450000", "lines": [{"cpt": "29888", "amount": "Rs 350000"}, {"cpt": "29881", "amount": "Rs 100000"}]}
        num_fix = {"lines": [{"amount": "350000"}, {"amount": "100000"}], "total": "450000"}

        with patch.object(intake, "ask_json", side_effect=[bad_conflict, inv_ok, est_ok, num_fix]) as mock_llm:
            out = extract(conflict_folder, offline=False)
            self.assertEqual(mock_llm.call_count, 4)
            self.assertIsInstance(mock_llm.call_args_list[3].args[1][0], tuple)
            self.assertEqual(mock_llm.call_args_list[3].args[1][0][0], "image/png")
            self.assertEqual(out["estimate"]["lines"][1]["amount"], "100000")
            self.assertEqual(
                validate(out, conflict_folder),
                ["knee side conflict: MRI says left, estimate says right"],
            )

        # If numeric re-read also mis-sums (350000 + 100005 != 450000), validation still catches it.
        bad_conflict2 = extract(conflict_folder, offline=True)
        bad_conflict2["estimate"]["lines"][1]["amount"] = "100005"
        bad_sum = {"lines": [{"amount": "350000"}, {"amount": "100005"}], "total": "450000"}
        with patch.object(intake, "ask_json", side_effect=[bad_conflict2, inv_ok, est_ok, bad_sum]):
            out2 = extract(conflict_folder, offline=False)
            probs = validate(out2, conflict_folder)
            self.assertTrue(any("line items do not add up" in p for p in probs))
            self.assertTrue(any("knee side conflict" in p for p in probs))
