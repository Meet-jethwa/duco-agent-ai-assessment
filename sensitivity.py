"""Sensitivity analysis across open policy assumptions."""
from itertools import product
from cob import calculate_cob, DEFAULT_PLANS_PATH, default_order_for_member, load_plans

# The first value of each list is the base case.
OPTIONS = {"cob_method": ["standard", "non_dup"], "cut_29881": [False, True],
           "opd_physio_covered": [True, False], "order": ["textbook", "swap"]}
WHERE = {"cob_method": "policy wording: 'multiple policies' or 'contribution' clause",
         "cut_29881": "policy wording: 'multiple surgical procedures' clause",
         "opd_physio_covered": "benefit schedule: OPD / physiotherapy",
         "order": "your own choice: which insurer to claim first"}


def run(claims, assume, plans_path=DEFAULT_PLANS_PATH):
    override = None
    if assume["order"] == "swap":
        _, plans = load_plans(plans_path)
        override = {c["claim_id"]: default_order_for_member(c["member"], plans)[::-1] for c in claims}
    return calculate_cob(claims, assume["cob_method"], assume["cut_29881"], assume["opd_physio_covered"],
                         override, plans_path=plans_path)


def _letter_view(result):
    return [(c["primary_insurer"], c["allowed"], c["primary_paid"], c["secondary_paid"]) for c in result["claims"]]


def analyse(claims, answers, plans_path=DEFAULT_PLANS_PATH):
    open_items = [k for k in OPTIONS if k not in answers]
    scenarios = []
    for values in product(*(OPTIONS[k] for k in open_items)):
        assume = {**answers, **dict(zip(open_items, values))}
        scenarios.append({"assume": assume, "result": run(claims, assume, plans_path=plans_path)})
    questions, no_effect = [], []
    for item in open_items:
        groups = {}  # scenarios that differ only in this item
        for s in scenarios:
            key = tuple(sorted((k, v) for k, v in s["assume"].items() if k != item))
            groups.setdefault(key, []).append(s["result"])
        swing = max(max(r["totals"]["patient"] for r in g) - min(r["totals"]["patient"] for r in g)
                    for g in groups.values())
        letters = any(_letter_view(g[0]) != _letter_view(r) for g in groups.values() for r in g)
        if swing or letters:
            questions.append({"item": item, "swing": swing, "changes_letters": letters, "where": WHERE[item]})
        else:
            no_effect.append(item)
    questions.sort(key=lambda q: -q["swing"])
    return {"scenarios": scenarios, "questions": questions, "no_effect": no_effect}
