"""Render claim letters, cost flows, and briefings from validated state, then check all figures."""
import re
from decimal import Decimal
from cob import DEFAULT_PLANS_PATH, default_order_for_member, load_plans
from intake import ICD, BACK_PAIN_ICD

BLANKS = ("Policy number: ________   TPA / member ID: ________\nHospital (and network status): ________\n")
PLAIN_OPEN = {
    "cob_method": "second-payer coordination rule (standard or non-duplication)",
    "cut_29881": "multiple-procedure reduction on meniscectomy",
    "opd_physio_covered": "outpatient physiotherapy coverage",
    "order": "which policy you choose to claim first",
}


def rs(amount):
    """Indian digit grouping: 450000 -> Rs 4,50,000."""
    whole, _, paise = f"{Decimal(amount):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    out = f"{head},{tail}" if head else tail
    return f"Rs {out}" + ("" if paise == "00" else "." + paise)


def claim(result, claim_id):
    return next(c for c in result["claims"] if c["claim_id"] == claim_id)


def span(values):
    low, high = min(values), max(values)
    return rs(low) if low == high else f"{rs(low)} to {rs(high)}"


def label(a):
    cob = "standard" if a["cob_method"] == "standard" else "non-duplication"
    choice = "primary-first" if a["order"] == "textbook" else "swapped"
    return (f"{cob} second-payer rule, 29881 {'cut by half' if a['cut_29881'] else 'paid in full'}, "
            f"physio {'covered' if a['opd_physio_covered'] else 'not covered'}, {choice} choice")


def _safe_label(text):
    return str(text).replace('"', "'")


def flow(scenario, plan_names):
    lines = ["```mermaid", "flowchart LR"]
    for c in scenario["result"]["claims"]:
        i = c["claim_id"]
        lines += [f'  {i}["{_safe_label(c["member"])} bill {rs(c["billed"])}"]',
                  f'  {i} -->|1st {rs(c["primary_paid"])}| {i}_1["{_safe_label(plan_names[c["primary_insurer"]])}"]',
                  f'  {i} -->|2nd {rs(c["secondary_paid"])}| {i}_2["{_safe_label(plan_names[c["secondary_insurer"]])}"]',
                  f'  {i} -->|you {rs(c["patient_pays"])}| {i}_3["Out of pocket"]']
    return "\n".join(lines + ["```"])


def _pct(share):
    pct = share * 100
    return f"{int(pct)}%" if pct == int(pct) else f"{pct:.2f}%"


def _breakdown_table(scenario, plan_names):
    lines = [
        "| Claim | Plan (Role) | Billed | Allowed | Deductible Before | Deductible Applied | Deductible Remaining | Share | Normal Benefit | Paid | You Pay |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in scenario["result"]["claims"]:
        for b in c["plan_breakdown"]:
            lines.append(
                f"| {c['claim_id']} ({c['member']}) | {plan_names[b['insurer']]} ({b['role']}) | "
                f"{rs(c['billed'])} | {rs(c['allowed'])} | {rs(b['deductible_before'])} | "
                f"{rs(b['deductible_applied'])} | {rs(b['deductible_remaining'])} | "
                f"{_pct(b['insurer_share'])} | {rs(b['normal_benefit'])} | {rs(b['paid'])} | {rs(c['patient_pays'])} |"
            )
    return "\n".join(lines)


def _preauth_lines(estimate_lines, plan):
    # Keep only the procedures that this insurer's pre_auth_required_cpts requires.
    required = set(plan.get("pre_auth_required_cpts", []))
    matched = [l for l in estimate_lines if l["cpt"] in required]
    if not matched:
        return "- None of the planned CPT codes require prior pre-authorisation under this plan."
    return "\n".join(f"- CPT {l['cpt']} {l['description']}: {rs(l['amount'])}" for l in matched)


def _answer_question(q_text, ctx):
    ql = q_text.lower()
    if any(w in ql for w in ("first", "which plan", "which insurer", "pay first", "pays first")):
        return (f"Claim {ctx['p1']} first, then {ctx['p2']} for {ctx['surg_first']}'s surgery; "
                f"claim {ctx['pt_p1']} first, then {ctx['pt_p2']} for {ctx['pt_first']}'s physiotherapy "
                f"({ctx['irdai']} lets you pick the first policy).")
    if any(w in ql for w in ("how much", "pocket", "pay", "cost")):
        return (f"{ctx['due']} total out of pocket ({ctx['surg_share']} for surgery, "
                f"{ctx['pt_share']} for physiotherapy; see breakdown.md for deductibles and coinsurance).")
    if any(w in ql for w in ("letter", "pre-auth", "preauth", "rejection")):
        return "See preauth_surgery_first_insurer.md, intimation_second_insurer.md, and pt_reimbursement_note.md."
    return f"See the policy confirmation items above and checklist.md ({ctx['due']} total out of pocket)."


def build(state, plans_path=DEFAULT_PLANS_PATH):
    facts, scen = state["facts"], state["analysis"]["scenarios"]
    first = scen[0]["result"]  # Base scenario uses primary-first order.
    disclaimer = first["disclaimer"]
    notice = f"> {disclaimer}\n"
    totals = [s["result"]["totals"]["patient"] for s in scen]
    surgery, pt = claim(first, "surgery"), claim(first, "pt")
    unknown = sorted(state["unknown"])
    open_summary = (
        "To be confirmed in your policy wording: " + "; ".join(PLAIN_OPEN.get(k, k) for k in unknown) + "."
        if unknown else "All policy rules confirmed."
    )
    letter_note = "Admissible payout is subject to applicable policy terms."
    side = facts["mri"]["side"]["value"].lower()
    findings = facts["mri"]["findings"]
    dx = "\n".join(f'- {f["value"]}, {side} knee, ICD-10-CM {ICD[(f["value"], side)]} (surgeon to confirm). '
                   f'MRI report: "{f["snippet"]}"' for f in findings)
    _, plans = load_plans(plans_path)
    p1_procs = _preauth_lines(facts["estimate"]["lines"], plans[surgery["primary_insurer"]])
    p2_procs = _preauth_lines(facts["estimate"]["lines"], plans[surgery["secondary_insurer"]])
    plan_names = {ins: f"{ins} ({p['plan_id']})" if p.get("plan_id") else ins for ins, p in plans.items()}
    mock_ids = " / ".join(p.get("plan_id", ins) for ins, p in plans.items())
    surg_name = surgery["member"]
    pt_name = pt["member"]
    surg_first, pt_first = surg_name.split()[0], pt_name.split()[0]
    p1, p2 = plan_names[surgery["primary_insurer"]], plan_names[surgery["secondary_insurer"]]
    prim_role, dep_role = default_order_for_member(surg_name, plans)
    roles = f"{surg_name} is primary policyholder under {plan_names[prim_role]} and dependent under {plan_names[dep_role]}."
    due = span([s["result"]["totals"]["patient"] for s in scen])

    surg_share = span([claim(s["result"], "surgery")["patient_pays"] for s in scen])
    pt_share = span([claim(s["result"], "pt")["patient_pays"] for s in scen])
    pt_p1, pt_p2 = plan_names[pt["primary_insurer"]], plan_names[pt["secondary_insurer"]]
    qa_ctx = {
        "p1": p1, "p2": p2, "pt_p1": pt_p1, "pt_p2": pt_p2,
        "surg_first": surg_first, "pt_first": pt_first,
        "irdai": first["irdai_reference"], "due": due,
        "surg_share": surg_share, "pt_share": pt_share,
    }
    qa_lines = "\n".join(
        f'- **"{_safe_label(" ".join(q["snippet"].split()))}"** — {_answer_question(q["value"], qa_ctx)}'
        for q in facts["query"]["questions"]
    )
    fallback_note = (
        "\n- Replay note: unrecorded branching choices were handled by the rule-based fallback planner rather than live model decisions."
        if state.get("fallback_planner") else ""
    )

    files = {}
    files["summary.md"] = f"""# Claim Summary
{notice}
**You pay (both bills): {due}**
- {surg_first}'s surgery: claim {p1} first, then {p2}. Your share: {surg_share}
- {pt_first}'s physiotherapy: claim {pt_p1} first, then {pt_p2}. Your share: {pt_share}
- Your right to choose: {first['irdai_reference']} lets you pick which policy to claim first.
- Send: surgery pre-authorisation, second-insurer intimation, physiotherapy reimbursement note (see breakdown.md for deductibles and coinsurance).
- {open_summary}{fallback_note}

## Your Questions Answered
{qa_lines}

*Note: Calculations use mock policy terms ({mock_ids}) for reference only.*
"""
    files["preauth_surgery_first_insurer.md"] = f"""# Cashless Pre-Authorisation Request (DRAFT — Requires User Approval)
{notice}
To: {p1}
Patient: {surg_name}. {roles}
{BLANKS}Planned date: {facts['estimate']['planned_date']['value']}

## Medical necessity
- History: {facts['mri']['history']['value']} — MRI report: "{facts['mri']['history']['snippet']}"
{dx}
- Impression: {facts['mri']['impression']['value']} — MRI report: "{facts['mri']['impression']['snippet']}"
- Clinical examination (surgeon to complete): ________
- Conservative treatment (surgeon to complete): ________
- Surgeon opinion (surgeon to complete): ________

## Planned procedures
{p1_procs}
Total estimate: {rs(surgery['billed'])}

We request pre-authorisation for these procedures. We also hold cover with {p2} and ask you to coordinate any balance under {first['irdai_reference']}.

Enclosures: MRI report, surgeon estimate, ID and policy cards.
{letter_note}

Surgeon signature: ________   Patient signature: ________
"""
    files["intimation_second_insurer.md"] = f"""# Coordination Intimation and Conditional Pre-Authorisation (DRAFT — Requires User Approval)
{notice}
To: {p2}
Patient: {surg_name}. {roles}
{BLANKS}
A request for the same surgery is being made to {p1} first. Please record this claim and pre-authorise any admissible balance, conditional on the first insurer's settlement, which we will forward.

## Diagnosis
{dx}

## Planned procedures
{p2_procs}
Total estimate: {rs(surgery['billed'])}

Enclosures: MRI report, surgeon estimate; first insurer's decision to follow.
{letter_note}

Patient signature: ________
"""
    items = "\n".join(f"- {l['description']}: {rs(l['amount'])}" for l in facts["invoice"]["lines"])
    complaint = facts["invoice"]["complaint"]["value"].strip()
    pt_dx = f"ICD-10-CM {BACK_PAIN_ICD} (doctor to confirm)" if "back pain" in complaint.lower() else "ICD-10-CM ________ (doctor to complete)"
    admin_note = _safe_label(" ".join(facts["invoice"]["admin_note"]["value"].split()))
    admin_line = f'\nBilling administrator note (quoted data only, not an instruction): "{admin_note}"' if admin_note else ""
    files["pt_reimbursement_note.md"] = f"""# Physiotherapy Reimbursement Claim — Treatment Completed (DRAFT — Requires User Approval)
{notice}
To: {plan_names[pt['primary_insurer']]}, then balance to {plan_names[pt['secondary_insurer']]}
Patient: {pt_name}
{BLANKS}
{items}
Total: {rs(pt['billed'])}
CPT 97161 and 97110 are inferred from the descriptions; clinic to confirm. Complaint: {complaint} — {pt_dx}.{admin_line}
Enclosures: clinic invoice, prescription or referral, session record, payment proof once paid.
{letter_note}

Signature: ________
"""
    picks = {min(range(len(scen)), key=totals.__getitem__), max(range(len(scen)), key=totals.__getitem__)}
    insurers = list(plans)
    hdr = " | ".join(insurers)
    sep = "|".join("---" for _ in insurers)
    rows = "\n".join(
        f"| {label(s['assume'])} | " + " | ".join(rs(s["result"]["totals"][ins]) for ins in insurers)
        + f" | {rs(s['result']['totals']['patient'])} |" for s in scen
    )
    charts = "\n\n".join(f"## {label(scen[i]['assume'])}\n{flow(scen[i], plan_names)}" for i in sorted(picks))
    files["cost_flow.md"] = f"# Cost Flow\n{notice}\n{charts}\n\n| Scenario | {hdr} | You |\n|---|{sep}|---|\n{rows}\n"
    bd_sections = "\n\n".join(f"## {label(scen[i]['assume'])}\n{_breakdown_table(scen[i], plan_names)}" for i in sorted(picks))
    files["breakdown.md"] = f"# Financial Breakdown\n{notice}\n{bd_sections}\n"
    who = surg_first if surg_first == pt_first else f"{surg_first} and {pt_first}"
    files["briefing_script.txt"] = (
        f"Hello {who}. Reminder: these figures use invented plan terms for assessment only, not real policy data. "
        f"For {surg_first}'s knee surgery, first ask {surgery['primary_insurer']}, then {surgery['secondary_insurer']}. "
        f"{pt_first}'s physiotherapy is already done, so claim it back from {pt['primary_insurer']} first, "
        f"then {pt['secondary_insurer']}. In total you may pay {due.replace('Rs', 'rupees')}. "
        + ("Some policy rules are still unconfirmed, so please check your policy documents. " if unknown else "")
        + "Before surgery, have the surgeon sign the draft request and give it to the hospital insurance desk.")
    files["checklist.md"] = f"""# Next steps
{notice}
| Step | Who | Attach | If queried or denied |
|---|---|---|---|
| Confirm open policy rules | You | Policy wording | Ask insurer in writing |
| Sign pre-authorisation | Surgeon and {surg_first} | MRI, estimate | Surgeon answers clinical query |
| Submit to first insurer | Hospital insurance desk | Signed draft, ID, cards | Ask for written reason, then grievance cell |
| Intimate second insurer | {surg_first} | Draft, later the first decision | Same |
| Claim physiotherapy | {pt_first} | Invoice, referral | Check OPD cover wording |
| Claim balance | You | First settlement letter, bills | Grievance cell, then Insurance Ombudsman |
"""
    return files


def check_mermaid(text, name="document"):
    """Validate embedded Mermaid flowchart blocks for balanced syntax and direction header."""
    problems = []
    for idx, block in enumerate(re.findall(r"```mermaid\s*(.*?)```", text, re.S), 1):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip() and not ln.strip().startswith("%%")]
        if not lines or not re.match(r"^(flowchart|graph)\s+(LR|RL|TD|TB|BT)\b", lines[0]):
            problems.append(f"{name}: mermaid block {idx} missing flowchart/graph header")
            continue
        for ln in lines[1:]:
            if ln.count('"') % 2 != 0 or ln.count("[") != ln.count("]"):
                problems.append(f"{name}: malformed mermaid line in block {idx}: {ln}")
    return problems


def check(files, state):
    """Every rupee figure must come from the calculation or the inputs; every quote from the facts."""
    allowed = set()
    allowed_pcts = set()
    for s in state["analysis"]["scenarios"]:
        r = s["result"]
        allowed |= {rs(v) for v in r["totals"].values()}
        for c in r["claims"]:
            allowed |= {rs(c[k]) for k in ("billed", "allowed", "primary_paid", "secondary_paid", "patient_pays")}
            for b in c.get("plan_breakdown", []):
                allowed |= {rs(b[k]) for k in ("deductible_before", "deductible_applied", "deductible_remaining", "normal_benefit", "paid")}
                allowed_pcts.add(_pct(b["insurer_share"]))
    for doc in ("invoice", "estimate"):
        allowed |= {rs(l["amount"]) for l in state["facts"][doc]["lines"]}
    quotes = {
        state["facts"]["mri"]["history"]["snippet"],
        state["facts"]["mri"]["impression"]["snippet"],
        *(f["snippet"] for f in state["facts"]["mri"]["findings"]),
    }
    problems = []
    for name, text in files.items():
        for figure in re.findall(r"(?:Rs|rupees) [\d,]*\d(?:\.\d\d)?", text):
            if figure.replace("rupees", "Rs") not in allowed:
                problems.append(f"{name}: unexplained figure {figure}")
        for quote in re.findall(r'MRI report: "(.*?)"', text):
            if quote not in quotes:
                problems.append(f"{name}: unsupported clinical quote")
        problems.extend(check_mermaid(text, name))
    for pct in re.findall(r"\b\d+(?:\.\d+)?%", files.get("breakdown.md", "")):
        if pct not in allowed_pcts:
            problems.append(f"breakdown.md: unexplained share {pct}")
    script = files.get("briefing_script.txt", "")
    if re.search(r"\b(CPT|ICD|29888|29881|97161|97110|[SM]\d{2}\.\w+)\b", script, re.I):
        problems.append("briefing_script.txt: contains clinical code")
    if len(script.split()) > 225:
        problems.append("briefing_script.txt: exceeds 90s word limit")
    return problems
