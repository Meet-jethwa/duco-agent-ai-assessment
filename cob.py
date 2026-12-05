"""Coordination of benefits (COB) calculator for mock health plans."""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path

PAISE = Decimal("0.01")
DEFAULT_PLANS_PATH = Path(__file__).resolve().with_name("plans.json")
VALID_COB_METHODS = ("standard", "non_dup")
VALID_CATEGORIES = ("surgery", "opd_physio")
IRDAI_REFERENCE = (
    "IRDAI Master Circular 29.05.2024 (IRDAI/HLT/CIR/PRO/84/5/2024), para 18(a)"
)


def to_paise(value) -> Decimal:
    """Parse a number or numeric string and round to paise (0.01)."""
    # Reject bools and floats so binary floating-point drift never enters money math.
    if isinstance(value, bool) or isinstance(value, float) or value is None:
        raise ValueError(f"Money amount must be Decimal, int, or str; got {type(value).__name__}")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid money amount: {value!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"Money amount must be finite: {value!r}")
    return amount.quantize(PAISE, rounding=ROUND_HALF_UP)


def load_plans(plans_path: Path = DEFAULT_PLANS_PATH) -> tuple[str, dict]:
    """Load and validate plans.json, returning (disclaimer, plans_by_insurer)."""
    path = Path(plans_path)
    if not path.is_file():
        raise FileNotFoundError(f"Plans file not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("plans"), dict) or not data["plans"]:
        raise ValueError("plans.json must contain a non-empty 'plans' object")
    disclaimer = str(data.get("disclaimer", "")).strip()
    if "INVENTED" not in disclaimer.upper():
        raise ValueError("plans.json disclaimer must clearly state terms are INVENTED")

    plans = data["plans"]
    for insurer, plan in plans.items():
        if not isinstance(plan, dict) or not isinstance(plan.get("members"), dict):
            raise ValueError(f"Plan {insurer!r} must include a 'members' mapping")
        if to_paise(plan.get("annual_deductible_per_member")) < Decimal("0.00"):
            raise ValueError(f"Plan {insurer!r} deductible cannot be negative")
        try:
            share = Decimal(str(plan.get("insurer_share")))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Plan {insurer!r} has invalid insurer_share") from exc
        if not share.is_finite() or share <= Decimal("0") or share > Decimal("1"):
            raise ValueError(f"Plan {insurer!r} insurer_share must be in (0, 1]")
    return disclaimer, plans


def get_plan(insurer: str, plans_path: Path = DEFAULT_PLANS_PATH) -> dict:
    """Return one plan dictionary from plans.json by insurer name."""
    if not isinstance(insurer, str) or not insurer.strip():
        raise ValueError("insurer must be a non-empty string")
    query = insurer.strip().lower()
    disclaimer, plans = load_plans(plans_path)
    for key, plan in plans.items():
        if key.lower() == query:
            return {**plan, "disclaimer": disclaimer}
    raise ValueError(f"Unknown insurer: {insurer!r}")


def default_order_for_member(member: str, plans: dict) -> list[str]:
    """Return [primary_insurer, dependent_insurer] for a covered member."""
    primaries = [ins for ins, p in plans.items() if p["members"].get(member) == "primary"]
    dependents = [ins for ins, p in plans.items() if p["members"].get(member) == "dependent"]
    if len(primaries) != 1 or len(dependents) != 1:
        raise ValueError(
            f"Member {member!r} must have 1 primary and 1 dependent plan; "
            f"found primary={primaries}, dependent={dependents}"
        )
    return primaries + dependents


def resolve_order(claim: dict, plans: dict, order_override=None) -> list[str]:
    """Determine claim order from override dict or primary-first default."""
    member, claim_id = claim["member"], claim["claim_id"]
    default_order = default_order_for_member(member, plans)
    if order_override is None:
        return default_order
    if not isinstance(order_override, dict):
        raise ValueError("order_override must be a dict or None")

    if claim_id in order_override:
        chosen = order_override[claim_id]
    elif member in order_override:
        chosen = order_override[member]
    else:
        return default_order
    if chosen is None:
        return default_order

    if (
        not isinstance(chosen, (list, tuple))
        or len(chosen) != len(default_order)
        or len(set(chosen)) != len(chosen)
        or set(chosen) != set(default_order)
    ):
        raise ValueError(f"Claim {claim_id!r} order {chosen!r} must match {default_order!r}")
    return list(chosen)


def _validate_claim(claim: dict, index: int, plans: dict) -> tuple[date, int, dict]:
    """Validate one claim and return (service_date, index, normalized_claim)."""
    if not isinstance(claim, dict):
        raise ValueError(f"Claim at index {index} must be a dict")
    claim_id = str(claim.get("claim_id") or f"claim_{index + 1}")
    member = claim.get("member")
    if not isinstance(member, str) or not member.strip():
        raise ValueError(f"Claim {claim_id!r} is missing a valid 'member'")
    default_order_for_member(member, plans)

    category = claim.get("category")
    if category not in VALID_CATEGORIES:
        raise ValueError(f"Claim {claim_id!r} category must be one of {VALID_CATEGORIES}")

    raw_date = claim.get("service_date")
    if not isinstance(raw_date, str):
        raise ValueError(f"Claim {claim_id!r} service_date must be an ISO YYYY-MM-DD string")
    try:
        parsed_date = date.fromisoformat(raw_date)
    except ValueError as exc:
        raise ValueError(f"Claim {claim_id!r} has invalid service_date: {raw_date!r}") from exc

    items = claim.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError(f"Claim {claim_id!r} must have a non-empty 'items' list")
    normalized_items = []
    for item_idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"Claim {claim_id!r} item {item_idx} must be a dict")
        cpt = str(item.get("cpt", "")).strip()
        if not cpt:
            raise ValueError(f"Claim {claim_id!r} item {item_idx} is missing a CPT code")
        billed = to_paise(item.get("billed"))
        if billed < Decimal("0.00"):
            raise ValueError(f"Claim {claim_id!r} item {cpt!r} has negative billed amount")
        normalized_items.append({"cpt": cpt, "billed": billed})

    return parsed_date, index, {
        "claim_id": claim_id,
        "member": member,
        "service_date": raw_date,
        "category": category,
        "items": normalized_items,
    }


def compute_claim_amounts(
    items: list[dict], category: str, cut_29881: bool, opd_physio_covered: bool
) -> tuple[Decimal, Decimal, bool]:
    """Compute (billed, allowed, covered) rounded to paise."""
    billed = sum((item["billed"] for item in items), Decimal("0.00")).quantize(PAISE, rounding=ROUND_HALF_UP)
    if category == "opd_physio" and not opd_physio_covered:
        return billed, Decimal("0.00"), False

    allowed = Decimal("0.00")
    for item in items:
        amount = item["billed"]
        if cut_29881 and item["cpt"] == "29881":
            amount = (amount * Decimal("0.50")).quantize(PAISE, rounding=ROUND_HALF_UP)
        allowed += amount
    return billed, allowed.quantize(PAISE, rounding=ROUND_HALF_UP), True


def normal_benefit(allowed: Decimal, remaining_deductible: Decimal, share: Decimal) -> Decimal:
    """Calculate normal(plan) = max(0, allowed - remaining_deductible) * share."""
    after_deductible = max(Decimal("0.00"), allowed - remaining_deductible)
    return (after_deductible * share).quantize(PAISE, rounding=ROUND_HALF_UP)


def calculate_cob(
    claims: list[dict],
    cob_method: str,
    cut_29881: bool = False,
    opd_physio_covered: bool = True,
    order_override=None,
    plans_path: Path = DEFAULT_PLANS_PATH,
) -> dict:
    """Run coordination of benefits in date-of-service order with a yearly deductible ledger."""
    if cob_method not in VALID_COB_METHODS:
        raise ValueError(f"cob_method must be one of {VALID_COB_METHODS}; got {cob_method!r}")
    if not isinstance(cut_29881, bool) or not isinstance(opd_physio_covered, bool):
        raise ValueError("cut_29881 and opd_physio_covered must be booleans")
    if not isinstance(claims, (list, tuple)) or not claims:
        raise ValueError("claims must be a non-empty list")
    if order_override is not None and not isinstance(order_override, dict):
        raise ValueError("order_override must be a dict or None")

    disclaimer, plans = load_plans(plans_path)
    validated = [_validate_claim(claim, idx, plans) for idx, claim in enumerate(claims)]
    ids = [entry[2]["claim_id"] for entry in validated]
    if len(set(ids)) != len(ids):
        raise ValueError("claim_id values must be unique; the same claim cannot be paid twice")
    if order_override is not None:
        known = set(ids) | {entry[2]["member"] for entry in validated}
        unknown_keys = sorted(set(order_override) - known)
        if unknown_keys:
            raise ValueError(f"Unknown order_override keys: {unknown_keys}")

    # Claims must execute chronologically so deductible carry-over matches date of service.
    validated.sort(key=lambda entry: (entry[0], entry[1]))
    ledger: dict[tuple[int, str, str], Decimal] = {}
    processed_claims = []
    totals = {"billed": Decimal("0.00"), "allowed": Decimal("0.00"), "patient": Decimal("0.00")}
    totals.update({insurer: Decimal("0.00") for insurer in plans})

    for parsed_date, _, claim in validated:
        year, member = parsed_date.year, claim["member"]
        order = resolve_order(claim, plans, order_override)
        primary_ins, secondary_ins = order[0], order[1]
        for insurer in order:
            ledger.setdefault((year, member, insurer), to_paise(plans[insurer]["annual_deductible_per_member"]))

        billed, allowed, covered = compute_claim_amounts(
            claim["items"], claim["category"], cut_29881, opd_physio_covered
        )
        p_before, s_before = ledger[(year, member, primary_ins)], ledger[(year, member, secondary_ins)]
        p_share = Decimal(str(plans[primary_ins]["insurer_share"]))
        s_share = Decimal(str(plans[secondary_ins]["insurer_share"]))
        if covered:
            p_normal = normal_benefit(allowed, p_before, p_share)
            s_normal = normal_benefit(allowed, s_before, s_share)
            p_applied = min(p_before, allowed).quantize(PAISE, rounding=ROUND_HALF_UP)
            s_applied = min(s_before, allowed).quantize(PAISE, rounding=ROUND_HALF_UP)

            # Each plan that processes the claim reduces the member's remaining deductible.
            ledger[(year, member, primary_ins)] = (p_before - p_applied).quantize(PAISE, rounding=ROUND_HALF_UP)
            ledger[(year, member, secondary_ins)] = (s_before - s_applied).quantize(PAISE, rounding=ROUND_HALF_UP)

            primary_paid = min(p_normal, allowed)
            if cob_method == "standard":
                secondary_paid = min(s_normal, max(Decimal("0.00"), allowed - primary_paid))
            else:
                secondary_paid = max(Decimal("0.00"), s_normal - primary_paid)
            # Assumes the surgeon balance-bills the disallowed fee (so a 50% CPT 29881
            # cut increases patient responsibility by Rs 50,000) rather than writing it off.
            patient_pays = (billed - primary_paid - secondary_paid).quantize(PAISE, rounding=ROUND_HALF_UP)
        else:
            p_applied = s_applied = Decimal("0.00")
            p_normal = s_normal = Decimal("0.00")
            primary_paid = secondary_paid = Decimal("0.00")
            patient_pays = billed

        if min(primary_paid, secondary_paid, patient_pays) < Decimal("0.00") or (primary_paid + secondary_paid + patient_pays) != billed:
            raise AssertionError(f"Reconciliation failure on claim {claim['claim_id']}")

        insurer_totals = {insurer: Decimal("0.00") for insurer in plans}
        insurer_totals[primary_ins] = primary_paid
        insurer_totals[secondary_ins] = secondary_paid
        totals["billed"] += billed
        totals["allowed"] += allowed
        totals["patient"] += patient_pays
        totals[primary_ins] += primary_paid
        totals[secondary_ins] += secondary_paid

        plan_breakdown = [
            {
                "insurer": ins,
                "role": role,
                "deductible_before": bef,
                "deductible_applied": app,
                "deductible_remaining": ledger[(year, member, ins)],
                "insurer_share": sh,
                "normal_benefit": norm,
                "paid": paid,
            }
            for ins, role, bef, app, sh, norm, paid in (
                (primary_ins, "primary", p_before, p_applied, p_share, p_normal, primary_paid),
                (secondary_ins, "secondary", s_before, s_applied, s_share, s_normal, secondary_paid),
            )
        ]

        processed_claims.append({
            "claim_id": claim["claim_id"],
            "member": member,
            "service_date": claim["service_date"],
            "category": claim["category"],
            "covered": covered,
            "order": order,
            "billed": billed,
            "allowed": allowed,
            "primary_insurer": primary_ins,
            "primary_paid": primary_paid,
            "secondary_insurer": secondary_ins,
            "secondary_paid": secondary_paid,
            "insurer_totals": insurer_totals,
            "patient_pays": patient_pays,
            "deductibles_after": {ins: ledger[(year, member, ins)] for ins in order},
            "plan_breakdown": plan_breakdown,
        })

    ledger_view: dict[int, dict[str, dict[str, Decimal]]] = {}
    for (year, member, insurer), remaining in sorted(ledger.items()):
        ledger_view.setdefault(year, {}).setdefault(member, {})[insurer] = remaining

    return {
        "disclaimer": disclaimer,
        "irdai_reference": IRDAI_REFERENCE,
        "assumptions": {
            "cob_method": cob_method,
            "cut_29881": cut_29881,
            "opd_physio_covered": opd_physio_covered,
        },
        "claims": processed_claims,
        "totals": {k: v.quantize(PAISE, rounding=ROUND_HALF_UP) for k, v in totals.items()},
        "deductible_ledger": ledger_view,
    }
