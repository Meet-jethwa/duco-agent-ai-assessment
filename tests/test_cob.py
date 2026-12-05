"""Unit tests for plans.json and cob.py coordination-of-benefits logic."""

from decimal import Decimal
import unittest

from cob import calculate_cob, get_plan


def sample_claims():
    """Return assessment baseline claims: Aarav surgery (4.5L) and Priya PT (30k)."""
    return [
        {
            "claim_id": "pt",
            "member": "Priya Sen",
            "service_date": "2026-05-10",
            "category": "opd_physio",
            "items": [
                {"cpt": "97161", "billed": "5000.00"},
                {"cpt": "97110", "billed": "25000.00"},
            ],
        },
        {
            "claim_id": "surgery",
            "member": "Aarav Sen",
            "service_date": "2026-06-01",
            "category": "surgery",
            "items": [
                {"cpt": "29888", "billed": "350000.00"},
                {"cpt": "29881", "billed": "100000.00"},
            ],
        },
    ]


class TestPlansAndCob(unittest.TestCase):
    def test_get_plan_returns_invented_plans_and_rejects_unknown(self):
        plan_a = get_plan("Insurer1")
        plan_b = get_plan("Insurer2")

        self.assertIn("INVENTED", plan_a["disclaimer"])
        self.assertEqual(plan_a["members"], {"Priya Sen": "primary", "Aarav Sen": "dependent"})
        self.assertEqual(plan_a["annual_deductible_per_member"], "10000.00")
        self.assertEqual(plan_a["insurer_share"], "0.80")
        self.assertEqual(plan_a["cob_method"], "unspecified")
        self.assertEqual(plan_a["multiple_procedure_reduction_29881"], "unspecified")
        self.assertEqual(plan_a["opd_physio_covered"], "assumed")

        self.assertEqual(plan_b["insurer"], "Insurer2")
        self.assertEqual(plan_b["members"], {"Aarav Sen": "primary", "Priya Sen": "dependent"})
        self.assertEqual(plan_b["annual_deductible_per_member"], "25000.00")
        self.assertEqual(plan_b["insurer_share"], "0.90")

        with self.assertRaises(ValueError):
            get_plan("Plan B")
        with self.assertRaises(ValueError):
            get_plan("Insurer99")
        with self.assertRaises(ValueError):
            get_plan("")

    def test_textbook_four_scenarios_match_exact_table(self):
        # (cob_method, cut_29881) -> (surg_B, surg_A, surg_pat, pt_A, pt_B, pt_pat, total_pat)
        expected_table = {
            ("standard", False): ("382500.00", "67500.00", "0.00", "16000.00", "4500.00", "9500.00", "9500.00"),
            ("standard", True): ("337500.00", "62500.00", "50000.00", "16000.00", "4500.00", "9500.00", "59500.00"),
            ("non_dup", False): ("382500.00", "0.00", "67500.00", "16000.00", "0.00", "14000.00", "81500.00"),
            ("non_dup", True): ("337500.00", "0.00", "112500.00", "16000.00", "0.00", "14000.00", "126500.00"),
        }

        for (method, cut), expected in expected_table.items():
            with self.subTest(method=method, cut_29881=cut):
                result = calculate_cob(sample_claims(), cob_method=method, cut_29881=cut)
                by_id = {c["claim_id"]: c for c in result["claims"]}
                surg = by_id["surgery"]
                pt = by_id["pt"]

                self.assertEqual(surg["order"], ["Insurer2", "Insurer1"])
                self.assertEqual(pt["order"], ["Insurer1", "Insurer2"])
                self.assertEqual(
                    (
                        str(surg["insurer_totals"]["Insurer2"]),
                        str(surg["insurer_totals"]["Insurer1"]),
                        str(surg["patient_pays"]),
                        str(pt["insurer_totals"]["Insurer1"]),
                        str(pt["insurer_totals"]["Insurer2"]),
                        str(pt["patient_pays"]),
                        str(result["totals"]["patient"]),
                    ),
                    expected,
                )

    def test_opd_not_covered_patient_totals_and_untouched_deductible(self):
        std = calculate_cob(
            sample_claims(), cob_method="standard", cut_29881=False, opd_physio_covered=False
        )
        non_dup = calculate_cob(
            sample_claims(), cob_method="non_dup", cut_29881=False, opd_physio_covered=False
        )

        self.assertEqual(std["totals"]["patient"], Decimal("30000.00"))
        self.assertEqual(non_dup["totals"]["patient"], Decimal("97500.00"))
        # Uncovered OPD claims should not consume Priya Sen's annual deductibles.
        self.assertEqual(
            std["deductible_ledger"][2026]["Priya Sen"],
            {"Insurer1": Decimal("10000.00"), "Insurer2": Decimal("25000.00")},
        )
        pt_uncovered = [c for c in std["claims"] if c["claim_id"] == "pt"][0]
        self.assertEqual(
            pt_uncovered["plan_breakdown"],
            [
                {"insurer": "Insurer1", "role": "primary", "deductible_before": Decimal("10000.00"),
                 "deductible_applied": Decimal("0.00"), "deductible_remaining": Decimal("10000.00"),
                 "insurer_share": Decimal("0.80"), "normal_benefit": Decimal("0.00"), "paid": Decimal("0.00")},
                {"insurer": "Insurer2", "role": "secondary", "deductible_before": Decimal("25000.00"),
                 "deductible_applied": Decimal("0.00"), "deductible_remaining": Decimal("25000.00"),
                 "insurer_share": Decimal("0.90"), "normal_benefit": Decimal("0.00"), "paid": Decimal("0.00")},
            ],
        )

    def test_invariants_and_order_swap_under_these_plans(self):
        orders = [
            None,
            {"surgery": ["Insurer1", "Insurer2"]},
            {"pt": ["Insurer2", "Insurer1"]},
            {"surgery": ["Insurer1", "Insurer2"], "pt": ["Insurer2", "Insurer1"]},
        ]

        for method in ("standard", "non_dup"):
            for cut in (False, True):
                for opd_covered in (True, False):
                    default_res = calculate_cob(
                        sample_claims(),
                        cob_method=method,
                        cut_29881=cut,
                        opd_physio_covered=opd_covered,
                    )
                    for override in orders[1:]:
                        swapped = calculate_cob(
                            sample_claims(),
                            cob_method=method,
                            cut_29881=cut,
                            opd_physio_covered=opd_covered,
                            order_override=override,
                        )
                        totals = swapped["totals"]
                        self.assertEqual(
                            totals["Insurer1"] + totals["Insurer2"] + totals["patient"],
                            totals["billed"],
                        )
                        self.assertGreaterEqual(totals["Insurer1"], Decimal("0.00"))
                        self.assertGreaterEqual(totals["Insurer2"], Decimal("0.00"))
                        self.assertGreaterEqual(totals["patient"], Decimal("0.00"))
                        # Under these plans, swapping claim order preserves patient total.
                        self.assertEqual(totals["patient"], default_res["totals"]["patient"])

                    # Swapping order on both claims changes how much each insurer pays.
                    flipped = calculate_cob(
                        sample_claims(),
                        cob_method=method,
                        cut_29881=cut,
                        opd_physio_covered=True,
                        order_override=orders[3],
                    )
                    self.assertNotEqual(
                        flipped["totals"]["Insurer1"], default_res["totals"]["Insurer1"]
                    )
                    self.assertNotEqual(
                        flipped["totals"]["Insurer2"], default_res["totals"]["Insurer2"]
                    )

    def test_chronological_order_and_deductible_carryover_across_claims_and_years(self):
        # Pass June claim before May claim to verify date-of-service sorting.
        claims = [
            {
                "claim_id": "aarav_june_2026",
                "member": "Aarav Sen",
                "service_date": "2026-06-15",
                "category": "surgery",
                "items": [{"cpt": "29888", "billed": "20000.00"}],
            },
            {
                "claim_id": "aarav_may_2026",
                "member": "Aarav Sen",
                "service_date": "2026-05-01",
                "category": "surgery",
                "items": [{"cpt": "29888", "billed": "15000.00"}],
            },
            {
                "claim_id": "aarav_jan_2027",
                "member": "Aarav Sen",
                "service_date": "2027-01-10",
                "category": "surgery",
                "items": [{"cpt": "29888", "billed": "15000.00"}],
            },
        ]

        res = calculate_cob(claims, cob_method="standard")
        self.assertEqual(
            [c["claim_id"] for c in res["claims"]],
            ["aarav_may_2026", "aarav_june_2026", "aarav_jan_2027"],
        )

        may, june, jan_2027 = res["claims"]
        # May 2026 (15k): B rem ded 25k->10k (pays 0); A rem ded 10k->0 (normal=(15k-10k)*0.8=4k).
        self.assertEqual(may["primary_paid"], Decimal("0.00"))
        self.assertEqual(may["secondary_paid"], Decimal("4000.00"))
        self.assertEqual(
            may["deductibles_after"],
            {"Insurer2": Decimal("10000.00"), "Insurer1": Decimal("0.00")},
        )
        self.assertEqual(
            may["plan_breakdown"],
            [
                {"insurer": "Insurer2", "role": "primary", "deductible_before": Decimal("25000.00"),
                 "deductible_applied": Decimal("15000.00"), "deductible_remaining": Decimal("10000.00"),
                 "insurer_share": Decimal("0.90"), "normal_benefit": Decimal("0.00"), "paid": Decimal("0.00")},
                {"insurer": "Insurer1", "role": "secondary", "deductible_before": Decimal("10000.00"),
                 "deductible_applied": Decimal("10000.00"), "deductible_remaining": Decimal("0.00"),
                 "insurer_share": Decimal("0.80"), "normal_benefit": Decimal("4000.00"), "paid": Decimal("4000.00")},
            ],
        )

        # June 2026 (20k): B carries over 10k ded ((20k-10k)*0.9=9k); A has 0 ded left (20k*0.8=16k -> capped at 11k).
        self.assertEqual(june["primary_paid"], Decimal("9000.00"))
        self.assertEqual(
            june["plan_breakdown"],
            [
                {"insurer": "Insurer2", "role": "primary", "deductible_before": Decimal("10000.00"),
                 "deductible_applied": Decimal("10000.00"), "deductible_remaining": Decimal("0.00"),
                 "insurer_share": Decimal("0.90"), "normal_benefit": Decimal("9000.00"), "paid": Decimal("9000.00")},
                {"insurer": "Insurer1", "role": "secondary", "deductible_before": Decimal("0.00"),
                 "deductible_applied": Decimal("0.00"), "deductible_remaining": Decimal("0.00"),
                 "insurer_share": Decimal("0.80"), "normal_benefit": Decimal("16000.00"), "paid": Decimal("11000.00")},
            ],
        )
        self.assertEqual(june["secondary_paid"], Decimal("11000.00"))
        self.assertEqual(june["patient_pays"], Decimal("0.00"))

        # Jan 2027 (15k): new calendar year resets annual deductibles.
        self.assertEqual(jan_2027["primary_paid"], Decimal("0.00"))
        self.assertEqual(jan_2027["secondary_paid"], Decimal("4000.00"))

    def test_paise_rounding(self):
        claims = [
            {
                "claim_id": "odd_paise",
                "member": "Priya Sen",
                "service_date": "2026-07-01",
                "category": "surgery",
                "items": [{"cpt": "29881", "billed": "20001.01"}],
            }
        ]
        res = calculate_cob(claims, cob_method="standard", cut_29881=True)
        claim = res["claims"][0]
        # 20001.01 * 0.50 = 10000.505 -> 10000.51; (10000.51 - 10000) * 0.80 = 0.408 -> 0.41
        self.assertEqual(claim["allowed"], Decimal("10000.51"))
        self.assertEqual(claim["primary_paid"], Decimal("0.41"))
        self.assertEqual(claim["secondary_paid"], Decimal("0.00"))
        self.assertEqual(claim["patient_pays"], Decimal("20000.60"))
        self.assertIn("INVENTED", res["disclaimer"])
        self.assertIn("IRDAI/HLT/CIR/PRO/84/5/2024", res["irdai_reference"])

    def test_input_validation_errors(self):
        with self.assertRaises(ValueError):
            calculate_cob(sample_claims(), cob_method="unspecified")
        with self.assertRaises(ValueError):
            calculate_cob([], cob_method="standard")
        with self.assertRaises(ValueError):
            calculate_cob(
                [
                    {
                        "claim_id": "bad_float",
                        "member": "Priya Sen",
                        "service_date": "2026-05-10",
                        "category": "opd_physio",
                        "items": [{"cpt": "97110", "billed": 30000.0}],
                    }
                ],
                cob_method="standard",
            )
        with self.assertRaises(ValueError):
            calculate_cob(
                [
                    {
                        "claim_id": "bad_date",
                        "member": "Priya Sen",
                        "service_date": "10-05-2026",
                        "category": "opd_physio",
                        "items": [{"cpt": "97110", "billed": "30000"}],
                    }
                ],
                cob_method="standard",
            )
        with self.assertRaises(ValueError):
            calculate_cob(sample_claims(), cob_method="standard", order_override=["Insurer1", "Insurer2"])
        with self.assertRaises(ValueError):
            calculate_cob(sample_claims(), cob_method="standard", order_override={"surgery": []})

    def test_rejects_duplicate_claims_and_misspelt_override(self):
        with self.assertRaises(ValueError):
            calculate_cob([sample_claims()[1]] * 2, cob_method="standard")
        with self.assertRaises(ValueError):
            calculate_cob(sample_claims(), cob_method="standard", order_override={"typo": []})


if __name__ == "__main__":
    unittest.main()
