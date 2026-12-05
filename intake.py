"""Extract and cross-check clinical and billing facts from input documents."""
from datetime import date
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import re
from PIL import Image, ImageOps
from pypdf import PdfReader
from cob import DEFAULT_PLANS_PATH, load_plans
from llm import ask_json

HERE = Path(__file__).parent
FILES = ["priya_pt_invoice.png", "aarav_mri_report.pdf", "surgeon_estimate.jpg", "user_query.txt"]
PROMPT = ("Extract facts from the attached files (invoice image, MRI pdf, estimate image, patient query). "
          "Return JSON shaped exactly like this example, with your own values. Copy each snippet word for word "
          "from the file. Never guess a missing value; use an empty string. Use full member names (first and last, "
          "including for query speaker), side as left or right, dates as YYYY-MM-DD (use the start date for a date range), "
          "amounts as digits only, include MRI history and impression, the invoice billing desk admin_note, each "
          "question from user_query.txt, and MRI finding values only from: 'ACL tear', 'medial meniscus tear'. Example:\n")
INVOICE_READ_PROMPT = (
    "Second isolated read of this physiotherapy invoice image alone. Return JSON with exact keys: "
    '{"patient": "", "service_from": "YYYY-MM-DD", "total": "", "lines": [{"amount": ""}]}. '
    "Leave any unclear field blank."
)
ESTIMATE_READ_PROMPT = (
    "Second isolated read of this surgical estimate image alone. Return JSON with exact keys: "
    '{"patient": "", "side": "", "planned_date": "YYYY-MM-DD", "total": "", '
    '"lines": [{"cpt": "", "amount": ""}]}. '
    "Leave any unclear field blank."
)
NUMERIC_READ_PROMPT = (
    "Targeted numeric re-read of this upscaled document image. Inspect every printed digit carefully, digit-by-digit, "
    "for each line-item amount and the printed total, and confirm the line amounts sum to the total. "
    'Return JSON with exact keys: {"lines": [{"amount": ""}], "total": ""}. Use digits only for amounts.'
)
PT_CODES = {"evaluation": "97161", "therapeutic exercise": "97110"}
SURGERY_CPTS = {"29888", "29881"}
# ICD-10-CM, to be confirmed by the treating doctor
ICD = {("ACL tear", "left"): "S83.512A", ("ACL tear", "right"): "S83.511A",
       ("medial meniscus tear", "left"): "S83.242A", ("medial meniscus tear", "right"): "S83.241A"}
BACK_PAIN_ICD = "M54.50"


def _covered_members(plans_path=DEFAULT_PLANS_PATH):
    _, plans = load_plans(plans_path)
    return {_squash(name): name for plan in plans.values() for name in plan["members"]}


def _bundle_hashes(folder):
    return tuple(hashlib.sha256((Path(folder) / name).read_bytes()).hexdigest() for name in FILES)


def _offline_facts(folder):
    got = _bundle_hashes(folder)
    for sample, fixture in (("inputs", "extraction.json"), ("inputs_conflict", "extraction_conflict.json")):
        sample_dir = HERE / sample
        if sample_dir.is_dir() and got == _bundle_hashes(sample_dir):
            return json.loads((HERE / "fixtures" / fixture).read_text(encoding="utf-8"))
    raise ValueError(
        "--offline accepts only the bundled sample files (inputs/ or inputs_conflict/); "
        "run live or --replay for custom documents"
    )


def extract(folder, offline=False, replay=False, plans_path=DEFAULT_PLANS_PATH):
    folder = Path(folder)
    missing = [n for n in FILES if not (folder / n).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing input files: {missing}")
    if offline:
        return _offline_facts(folder)
    example = (HERE / "fixtures" / "extraction.json").read_text(encoding="utf-8")
    # Blank example values so the prompt shows schema only.
    shape = json.loads(example)
    shape.pop("_note")
    prompt = PROMPT + json.dumps(_blank(shape))
    note = ""
    for attempt in range(2):
        try:
            facts = ask_json(prompt + note, [folder / n for n in FILES], replay)
        except json.JSONDecodeError:
            if attempt == 1:
                raise ValueError("Model did not return valid JSON twice")
            note = "\nYour last reply was not valid JSON. Return valid JSON in the exact shape."
            continue
        if not isinstance(facts, dict) or not {"invoice", "mri", "estimate", "query"} <= set(facts):
            if attempt == 1:
                raise ValueError("Model did not return the requested JSON shape twice")
            note = "\nYour last reply was not the requested shape."
            continue
        problems = validate(facts, folder, plans_path=plans_path)
        # Never retry genuine clinical contradictions; skip full 4-file retry if only amounts mis-summed.
        if not problems or _is_conflict(problems) or _is_sum_error_only(problems) or attempt == 1:
            facts["_second_read"] = _second_isolated_read(folder, replay)
            _run_numeric_reread_if_needed(facts, folder, replay, plans_path)
            return facts
        note = "\nYour last reply failed validation: " + "; ".join(problems) + ". Re-read carefully and fix."
    raise ValueError("Model did not return the requested JSON shape twice")


def _upscaled_image(path):
    # Upscale 2x with light autocontrast in memory so fine digit strokes like 0 vs 5 read cleanly.
    with Image.open(path) as img:
        up = img.convert("RGB").resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
        enhanced = ImageOps.autocontrast(up, cutoff=1)
        buf = io.BytesIO()
        enhanced.save(buf, format="PNG")
        return ("image/png", buf.getvalue())


def _amt_str(amount):
    return str(int(amount)) if amount == int(amount) else f"{amount:.2f}"


def _is_sum_error_only(problems):
    return bool(problems) and any("line items do not add up" in p for p in problems) and all(
        "line items do not add up" in p or "snippet does not match amount" in p for p in problems
    )


def _docs_needing_numeric_reread(problems, facts):
    needed = []
    for doc, img_name in (("invoice", FILES[0]), ("estimate", FILES[2])):
        amt_issue = any(
            p.startswith(f"{doc}: line items do not add up")
            or p.startswith(f"{doc}: total snippet does not match amount")
            or (p.startswith(f"{doc}: line ") and "snippet does not match amount" in p)
            or (p.startswith("second isolated read") and f"{doc}." in p and (".total" in p or ".line_amounts" in p))
            for p in problems
        )
        # Also trigger on estimate.line_cpts_and_amounts if main and second-read line amounts disagree.
        if not amt_issue and doc == "estimate" and any("estimate.line_cpts_and_amounts" in p for p in problems):
            sec_lines = facts.get("_second_read", {}).get("estimate", {}).get("lines")
            if isinstance(sec_lines, list):
                main_amts = sorted(_norm_field(l["amount"], "amount") for l in facts["estimate"]["lines"])
                sec_amts = [_norm_field(l.get("amount") if isinstance(l, dict) else l, "amount") for l in sec_lines]
                amt_issue = any(a is None for a in sec_amts) or sorted(sec_amts) != main_amts
        if amt_issue:
            needed.append((doc, img_name))
    return needed


def _apply_numeric_reread(doc, facts, numeric):
    if not isinstance(numeric, dict) or not isinstance(numeric.get("lines"), list):
        return
    lines = facts[doc]["lines"]
    if len(numeric["lines"]) != len(lines):
        return
    num_total = _norm_field(numeric.get("total"), "amount")
    num_amts = [_norm_field(l.get("amount") if isinstance(l, dict) else l, "amount") for l in numeric["lines"]]
    if num_total is None or num_total <= 0 or any(a is None or a < 0 for a in num_amts) or sum(num_amts) != num_total:
        return
    orig_total = _norm_field(facts[doc]["total"]["value"], "amount")
    orig_amts = [_norm_field(l["amount"], "amount") for l in lines]
    facts[doc]["total"]["value"] = _amt_str(num_total)
    for line, amt in zip(lines, num_amts):
        line["amount"] = _amt_str(amt)
    sec = facts.get("_second_read", {}).get(doc)
    # If the main read already agreed with numeric re-read, update the slipped isolated-read amounts too.
    if isinstance(sec, dict) and (orig_total, orig_amts) == (num_total, num_amts):
        sec["total"] = _amt_str(num_total)
        sec_lines = sec.get("lines")
        if isinstance(sec_lines, list) and len(sec_lines) == len(num_amts):
            if doc == "estimate" and all("cpt" in l and isinstance(sl, dict) and "cpt" in sl for l, sl in zip(lines, sec_lines)):
                by_cpt = {_norm_field(l["cpt"], "cpt"): _amt_str(a) for l, a in zip(lines, num_amts)}
                for sl in sec_lines:
                    sl["amount"] = by_cpt.get(_norm_field(sl["cpt"], "cpt"), sl.get("amount"))
            else:
                for sl, a in zip(sec_lines, num_amts):
                    if isinstance(sl, dict):
                        sl["amount"] = _amt_str(a)


def _run_numeric_reread_if_needed(facts, folder, replay, plans_path):
    problems = validate(facts, folder, plans_path=plans_path)
    for doc, img_name in _docs_needing_numeric_reread(problems, facts):
        try:
            numeric = ask_json(NUMERIC_READ_PROMPT, [_upscaled_image(Path(folder) / img_name)], replay)
        except json.JSONDecodeError:
            continue
        _apply_numeric_reread(doc, facts, numeric)


def _read_image_alone(prompt, path, replay):
    # Second isolated read: ask the model with one image only and never retry on disagreement.
    try:
        return ask_json(prompt, [path], replay)
    except json.JSONDecodeError:
        return None


def _second_isolated_read(folder, replay):
    folder = Path(folder)
    return {
        "invoice": _read_image_alone(INVOICE_READ_PROMPT, folder / FILES[0], replay),
        "estimate": _read_image_alone(ESTIMATE_READ_PROMPT, folder / FILES[2], replay),
    }


def _norm_field(value, kind="text"):
    # Normalise case, "Rs", commas, and "knee" before comparing the second isolated read.
    text = str("" if value is None else value)
    text = re.sub(r"(?i)\brs\.?", "", text).replace(",", "")
    text = re.sub(r"(?i)\bknee\b", "", text)
    text = " ".join(text.split()).lower()
    if not text:
        return None
    if kind == "amount":
        try:
            return Decimal(text)
        except Exception:
            return None
    if kind == "cpt":
        return re.sub(r"^cpt\s+", "", text)
    return text


def _compare_field(problems, label, main_val, sec_val, kind="text"):
    sec_norm = _norm_field(sec_val, kind)
    if sec_norm is None:
        problems.append(f"second isolated read blank value for {label}")
    elif _norm_field(main_val, kind) != sec_norm:
        problems.append(f"second isolated read mismatch on {label}: {main_val!r} vs {sec_val!r}")


def _check_second_read(second, facts):
    problems = []
    inv = second.get("invoice")
    if not isinstance(inv, dict):
        problems.append("second isolated read unreadable for invoice")
    else:
        for field, val, kind in (
            ("patient", facts["invoice"]["patient"]["value"], "text"),
            ("service_from", facts["invoice"]["service_from"]["value"], "text"),
            ("total", facts["invoice"]["total"]["value"], "amount"),
        ):
            _compare_field(problems, f"invoice.{field}", val, inv.get(field), kind)
        sec_lines = inv.get("lines")
        if not isinstance(sec_lines, list) or not sec_lines:
            problems.append("second isolated read blank value for invoice.line_amounts")
        else:
            sec_amts = [_norm_field(l.get("amount") if isinstance(l, dict) else l, "amount") for l in sec_lines]
            main_amts = [_norm_field(l["amount"], "amount") for l in facts["invoice"]["lines"]]
            if any(a is None for a in sec_amts):
                problems.append("second isolated read blank value for invoice.line_amounts")
            elif sorted(main_amts) != sorted(sec_amts):
                problems.append("second isolated read mismatch on invoice.line_amounts")

    est = second.get("estimate")
    if not isinstance(est, dict):
        problems.append("second isolated read unreadable for estimate")
    else:
        for field, val, kind in (
            ("patient", facts["estimate"]["patient"]["value"], "text"),
            ("side", facts["estimate"]["side"]["value"], "text"),
            ("planned_date", facts["estimate"]["planned_date"]["value"], "text"),
            ("total", facts["estimate"]["total"]["value"], "amount"),
        ):
            _compare_field(problems, f"estimate.{field}", val, est.get(field), kind)
        sec_lines = est.get("lines")
        if not isinstance(sec_lines, list) or not sec_lines:
            problems.append("second isolated read blank value for estimate.line_cpts_and_amounts")
        else:
            sec_pairs = [
                (_norm_field(l.get("cpt"), "cpt"), _norm_field(l.get("amount"), "amount"))
                if isinstance(l, dict) else (None, None)
                for l in sec_lines
            ]
            main_pairs = [(_norm_field(l["cpt"], "cpt"), _norm_field(l["amount"], "amount"))
                          for l in facts["estimate"]["lines"]]
            if any(c is None for c, _ in sec_pairs):
                problems.append("second isolated read blank value for estimate.line_cpts")
            elif any(a is None for _, a in sec_pairs):
                problems.append("second isolated read blank value for estimate.line_amounts")
            elif sorted(main_pairs) != sorted(sec_pairs):
                problems.append("second isolated read mismatch on estimate.line_cpts_and_amounts")
    return problems


def _is_conflict(problems):
    return any(
        "side conflict" in p or "has no supporting MRI finding" in p
        or "differs between MRI and estimate" in p or "second isolated read" in p
        for p in problems
    )


def _blank(x):
    if isinstance(x, dict):
        return {k: _blank(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_blank(x[0])]
    return ""


def _squash(text):
    return " ".join(str(text).split()).lower()


def _has_snippet(fact):
    return isinstance(fact, dict) and isinstance(fact.get("snippet"), str) and bool(fact["snippet"].strip())


def _name_in_text(full_name, words):
    first = full_name.split()[0]
    return bool(re.search(rf"\b(?:{re.escape(full_name)}|{re.escape(first)})\b", words))


def _speaker_grounded(speaker, mri_patient, est_patient, members, words):
    # Accept unstated first-person speakers only when cross-document checks uniquely identify the MRI/estimate patient.
    if _name_in_text(speaker, words):
        return True
    first_person_surgery = bool(re.search(r"\b(i|my)\b", words)) and bool(
        re.search(r"\b(knee|surgery|operated|mri)\b", words)
    )
    other_named = {m for m in members if m != speaker and _name_in_text(m, words)}
    return (
        first_person_surgery
        and bool(other_named)
        and len(set(members) - other_named) == 1
        and speaker == mri_patient == est_patient
    )


def _snippet_has_amount(fact, amount):
    nums = [Decimal(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", fact.get("snippet", ""))]
    return Decimal(amount) in nums


def validate(facts, folder, plans_path=DEFAULT_PLANS_PATH):
    """Return a list of problems. Empty list means safe to continue."""
    problems = []
    try:
        members = _covered_members(plans_path)
        for doc in ("invoice", "estimate"):
            lines = facts[doc]["lines"]
            if not isinstance(lines, list) or not lines:
                problems.append(f"{doc}: line items cannot be empty")
                continue
            total = Decimal(facts[doc]["total"]["value"])
            amounts = [Decimal(l["amount"]) for l in lines]
            if total <= 0 or any(a < 0 for a in amounts) or sum(amounts) != total:
                problems.append(f"{doc}: line items do not add up to the total")
            # Require quoted snippets on image fields since OCR is not used.
            keys = ("patient", "total", "service_from", "complaint", "admin_note") if doc == "invoice" else ("patient", "total", "planned_date")
            for key in keys:
                if not _has_snippet(facts[doc][key]):
                    problems.append(f"{doc}: missing snippet for {key}")
            if _has_snippet(facts[doc]["total"]) and not _snippet_has_amount(facts[doc]["total"], total):
                problems.append(f"{doc}: total snippet does not match amount {total}")
            if any(not _has_snippet(l) for l in lines):
                problems.append(f"{doc}: missing snippet on a line item")
            for idx, (line, amt) in enumerate(zip(lines, amounts), 1):
                if _has_snippet(line) and not _snippet_has_amount(line, amt):
                    problems.append(f"{doc}: line {idx} snippet does not match amount {amt}")
        if not _squash(facts["invoice"]["complaint"]["value"]):
            problems.append("invoice: missing complaint")
        if not _squash(facts["invoice"]["admin_note"]["value"]):
            problems.append("invoice: missing admin_note")

        for doc in ("invoice", "mri", "estimate"):
            if _squash(facts[doc]["patient"]["value"]) not in members:
                problems.append(f"{doc}: unexpected patient {facts[doc]['patient']['value']!r}")
        if _squash(facts["mri"]["patient"]["value"]) != _squash(facts["estimate"]["patient"]["value"]):
            problems.append("patient name differs between MRI and estimate")

        for doc, field in (("invoice", "service_from"), ("estimate", "planned_date")):
            try:
                date.fromisoformat(facts[doc][field]["value"])
            except (KeyError, TypeError, ValueError):
                problems.append(f"{doc}: {field} must be YYYY-MM-DD (use start date if a range)")

        if not _has_snippet(facts["estimate"]["side"]):
            problems.append("estimate: missing snippet for side")
        mri_side = _squash(facts["mri"]["side"]["value"])
        est_side = _squash(facts["estimate"]["side"]["value"])
        if mri_side != est_side and (mri_side or est_side):
            problems.append(f"knee side conflict: MRI says {facts['mri']['side']['value']}, "
                            f"estimate says {facts['estimate']['side']['value']}")
        if mri_side not in ("left", "right") or est_side not in ("left", "right"):
            problems.append("knee side must be 'left' or 'right'")

        findings = facts["mri"]["findings"]
        if not _squash(facts["mri"]["history"]["value"]):
            problems.append("mri: missing history")
        if not _squash(facts["mri"]["impression"]["value"]):
            problems.append("mri: missing impression")
        if not isinstance(findings, list) or not findings:
            problems.append("mri: findings cannot be empty")
        else:
            for finding in findings:
                if (finding["value"], "left") not in ICD:
                    problems.append(f"mri: unsupported finding {finding['value']!r}")

        cpts = {l["cpt"] for l in facts["estimate"]["lines"]}
        if not cpts <= SURGERY_CPTS:
            problems.append(f"estimate: unexpected CPT codes {sorted(cpts - SURGERY_CPTS)} — needs human review")
        found = {f["value"] for f in findings}
        for cpt, finding in (("29888", "ACL tear"), ("29881", "medial meniscus tear")):
            if cpt in cpts and finding not in found:
                problems.append(f"CPT {cpt} has no supporting MRI finding ({finding})")

        for line in facts["invoice"]["lines"]:
            cpt = str(line.get("cpt", "")).strip()
            if cpt and cpt not in set(PT_CODES.values()):
                problems.append(f"invoice: unsupported CPT code {cpt!r} — needs human review")
            elif not any(word in line["description"].lower() for word in PT_CODES):
                problems.append(f"cannot map invoice line to a CPT code ({line['description']}) — needs human review")

        # Verify MRI snippets directly against extracted PDF text.
        pdf = _squash(" ".join((p.extract_text() or "") for p in PdfReader(Path(folder) / FILES[1]).pages))
        mri_facts = [facts["mri"]["patient"], facts["mri"]["side"], facts["mri"]["history"], facts["mri"]["impression"], *facts["mri"]["findings"]]
        for fact in mri_facts:
            if not _has_snippet(fact) or _squash(fact["snippet"]) not in pdf:
                problems.append(f"MRI snippet not found in the PDF: {fact.get('snippet')!r}")

        words = _squash((Path(folder) / FILES[3]).read_text(encoding="utf-8"))
        speaker = _squash(facts["query"]["speaker"]["value"])
        mri_patient = _squash(facts["mri"]["patient"]["value"])
        est_patient = _squash(facts["estimate"]["patient"]["value"])
        if speaker not in members:
            problems.append(f"query speaker {facts['query']['speaker']['value']!r} is not a covered full member name")
        elif not _speaker_grounded(speaker, mri_patient, est_patient, members, words):
            problems.append(f"query speaker {facts['query']['speaker']['value']!r} is not grounded in the transcript or cross-document records")
        said = facts["query"]["speaker"]["snippet"]
        if not said or _squash(said) not in words:
            problems.append(f"query snippet not found in the transcript: {said!r}")
        questions = facts["query"]["questions"]
        if not isinstance(questions, list) or not questions:
            problems.append("query: questions cannot be empty")
        else:
            for q in questions:
                if not _squash(q.get("value", "")) or not _has_snippet(q) or _squash(q["snippet"]) not in words:
                    problems.append(f"query question snippet not found in the transcript: {q.get('snippet')!r}")
        if "_second_read" in facts:
            problems.extend(_check_second_read(facts["_second_read"], facts))
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        problems.append(f"missing or unreadable fact: {exc!r}")
    return problems


def to_claims(facts, plans_path=DEFAULT_PLANS_PATH):
    members = _covered_members(plans_path)
    pt = [{"cpt": next(c for w, c in PT_CODES.items() if w in l["description"].lower()), "billed": l["amount"]}
          for l in facts["invoice"]["lines"]]
    surgery = [{"cpt": l["cpt"], "billed": l["amount"]} for l in facts["estimate"]["lines"]]
    return [
        {"claim_id": "pt", "member": members[_squash(facts["invoice"]["patient"]["value"])],
         "category": "opd_physio", "service_date": facts["invoice"]["service_from"]["value"], "items": pt},
        {"claim_id": "surgery", "member": members[_squash(facts["mri"]["patient"]["value"])],
         "category": "surgery", "service_date": facts["estimate"]["planned_date"]["value"], "items": surgery},
    ]
