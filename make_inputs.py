"""Generate synthetic sample medical documents for local testing."""
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.pdfgen import canvas

TAG = "SYNTHETIC SAMPLE - NOT A REAL PATIENT RECORD"
INVOICE = [TAG, "Bandra Physio Clinic (fictional), Mumbai", "INVOICE - UNPAID", "Patient: Priya Sen",
           "Dates of service: 2026-09-07 to 2026-10-30", "Complaint: chronic back pain",
           "Physical Therapy Evaluation (1)          Rs 3000",
           "Therapeutic Exercise (9 sessions)        Rs 27000", "TOTAL                                    Rs 30000",
           "Note (billing desk): pt completed course, pls pay!"]
MRI = [TAG, "MRI LEFT KNEE - RADIOLOGY REPORT", "Patient: Aarav Sen", "Date: 2026-11-20",
       "History: sports injury.", "Findings: complete tear of the anterior cruciate ligament (ACL).",
       "There is also a medial meniscus tear.", "Impression: complete ACL tear and medial meniscus tear, left knee."]
ESTIMATE = [TAG, "SURGEON ESTIMATE", "Patient: Aarav Sen    Side: {side} knee", "Proposed date: 2026-12-18",
            "CPT 29888 Arthroscopically aided ACL reconstruction   Rs 350000",
            "CPT 29881 Arthroscopy knee surgical, meniscectomy     Rs 100000", "TOTAL Rs 450000"]
QUERY = ("Hi DuCO-Agent, I need to get my knee operated on soon, and Priya has some physical therapy bills "
         "lying around. We have Insurer1 (Plan A) and Insurer2 (Plan B). Can you help us figure out which plan "
         "pays first for my surgery and her bills? How much will we actually have to pay out of our own pocket? "
         "Also, we need the pre-auth letters generated for both insurers so we don't end up with a claim "
         "rejection. Please help!\n")


def picture(lines, path, crumpled=False):
    img = Image.new("RGB", (1000, 90 + 55 * len(lines)), (246, 243, 235))
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((40, 40 + 55 * i), line, fill=(25, 25, 60), font=ImageFont.load_default(24))
    if crumpled:  # creases, blur and tilt, so it looks scanned
        rnd = random.Random(7)
        for _ in range(14):
            draw.line([(rnd.randrange(1000), 0), (rnd.randrange(1000), img.height)], fill=(205, 200, 190), width=2)
        img = img.filter(ImageFilter.GaussianBlur(0.6)).rotate(2, expand=True, fillcolor=(120, 120, 120))
    img.save(path)


def make(folder, side="Left"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    picture(INVOICE, folder / "priya_pt_invoice.png", crumpled=True)
    picture([l.format(side=side) for l in ESTIMATE], folder / "surgeon_estimate.jpg")
    pdf = canvas.Canvas(str(folder / "aarav_mri_report.pdf"), invariant=1)
    for i, line in enumerate(MRI):
        pdf.drawString(60, 780 - 22 * i, line)
    pdf.save()
    (folder / "user_query.txt").write_text(QUERY, encoding="utf-8")


if __name__ == "__main__":
    make("inputs")
    make("inputs_conflict", side="Right")  # Intentional laterality mismatch for conflict testing.
    print("Created inputs/ and inputs_conflict/")
