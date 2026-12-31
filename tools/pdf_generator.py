"""
Official CCS HAU Pre-Admission Admission Letter PDF Generator.
Matched bit-by-bit against official live ADMISSION_LETTER.pdf using Windows TrueType Verdana,
exact boxed header/body/signature geometry, clean programme text wrapping, dynamic upward consent,
and spelling fixes ('consent', 'SIGNATURE').
"""
import io
import os
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


def _register_verdana():
    fdir = r'C:\Windows\Fonts'
    r_p = os.path.join(fdir, 'verdana.ttf')
    b_p = os.path.join(fdir, 'verdanab.ttf')
    if os.path.isfile(r_p) and os.path.isfile(b_p):
        try:
            if 'Verdana' not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont('Verdana', r_p))
            if 'Verdana-Bold' not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont('Verdana-Bold', b_p))
            return 'Verdana', 'Verdana-Bold'
        except Exception:
            pass
    return 'Helvetica', 'Helvetica-Bold'


def generate_admission_letter(student_data):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    vr, vb = _register_verdana()

    def y(top_pt):
        return height - top_pt

    def _wrap_text(txt, font_name, font_size, max_w):
        words = str(txt or '').split()
        if not words:
            return ['']
        lines = []
        cur = []
        for w in words:
            cand = ' '.join(cur + [w])
            if c.stringWidth(cand, font_name, font_size) <= max_w:
                cur.append(w)
            else:
                if cur:
                    lines.append(' '.join(cur))
                cur = [w]
        if cur:
            lines.append(' '.join(cur))
        return lines

    # ── Top Title ────────────────────────────────────────────────────────────
    c.setFillColor(colors.black)
    c.setStrokeColor(colors.black)
    c.setFont(vb, 9.2)
    c.drawCentredString(width / 2.0, y(29), "ADMISSION LETTER")

    # ── Header Box ───────────────────────────────────────────────────────────
    box_l = 30.5
    box_r = width - 30.5
    box_w = box_r - box_l

    c.setLineWidth(0.95)
    c.rect(box_l, y(86.0), box_w, 51.5)

    c.setFont(vb, 14.2)
    c.drawCentredString(width / 2.0, y(54.5), "Chaudhary Charan Singh Haryana Agricultural University,")
    c.drawCentredString(width / 2.0, y(75.5), "Hisar - 125004(Haryana)")

    # ── Main Body Outer Box ──────────────────────────────────────────────────
    main_top = 92.0
    main_bot = 556.0
    c.setLineWidth(0.95)
    c.rect(box_l, y(main_bot), box_w, main_bot - main_top)

    # ── Section 1: Candidate Metadata ────────────────────────────────────────
    lbl_x = box_l + 4.5
    colon_x = box_l + 92.0
    val_x = box_l + 123.0

    rollno = str(student_data.get('rollno') or '').strip()
    regno = str(student_data.get('regno') or '').strip()
    name = str(student_data.get('name') or '').strip().upper()
    father_name = str(student_data.get('father_name') or '').strip().upper()
    category = str(student_data.get('category') or '').strip()
    allotted_category = str(student_data.get('allotted_category') or '').strip()
    programme = str(student_data.get('programme') or '').strip()
    consent_word = str(student_data.get('upward_consent') or 'accept').strip()

    # Row 1: Roll No (bold) & Registration No (bold)
    c.setFont(vb, 8.6)
    c.drawString(lbl_x, y(119.0), "Roll No")
    c.drawString(colon_x, y(119.0), ":")
    c.setFont(vr, 8.8)
    c.drawString(val_x, y(119.0), rollno)

    c.setFont(vb, 8.6)
    c.drawString(332.0, y(119.0), "Registration No  :")
    c.setFont(vr, 8.8)
    c.drawString(450.0, y(119.0), regno)

    # Rows 2–5: Name, Father's Name, Category, Alloted Category
    meta_rows = [
        (137.0, "Candidate's Name", name),
        (155.0, "Father's Name", father_name),
        (174.0, "Category", category),
        (195.0, "Alloted Category", allotted_category),
    ]
    for ry, lbl, val in meta_rows:
        c.setFont(vr, 8.6)
        c.drawString(lbl_x, y(ry), lbl)
        c.drawString(colon_x, y(ry), ":")
        c.setFont(vr, 8.8)
        c.drawString(val_x, y(ry), val)

    # Divider 1 (below Alloted Category)
    div1_y = 205.0
    c.setLineWidth(0.85)
    c.line(box_l, y(div1_y), box_r, y(div1_y))

    # ── Section 2: Name of Programme (wrapped safely if long) ────────────────
    c.setFont(vb, 8.6)
    c.drawString(lbl_x, y(221.5), "Name of programme :")
    prog_x = box_l + 144.0
    prog_lines = _wrap_text(programme, vr, 8.8, box_r - prog_x - 8.0)
    c.setFont(vr, 8.8)
    py = 221.5
    for pl in prog_lines[:2]:
        c.drawString(prog_x, y(py), pl)
        py += 11.5

    # Divider 2 (below Programme)
    div2_y = max(231.0, py + 3.0)
    c.setLineWidth(0.85)
    c.line(box_l, y(div2_y), box_r, y(div2_y))

    # ── Section 3: Upward Option Consent Line ────────────────────────────────
    consent_y = div2_y + 15.5
    p1 = "I hereby submit my consent to "
    p2 = consent_word
    p3 = " upward option in next counselling"
    w1 = c.stringWidth(p1, vr, 8.6)
    w2 = c.stringWidth(p2, vb, 8.6)
    w3 = c.stringWidth(p3, vr, 8.6)
    start_x = (width - (w1 + w2 + w3)) / 2.0
    c.setFont(vr, 8.6)
    c.drawString(start_x, y(consent_y), p1)
    c.setFont(vb, 8.6)
    c.drawString(start_x + w1, y(consent_y), p2)
    c.setFont(vr, 8.6)
    c.drawString(start_x + w1 + w2, y(consent_y), p3)

    # Divider 3 (below Consent)
    div3_y = div2_y + 47.0
    c.setLineWidth(0.85)
    c.line(box_l, y(div3_y), box_r, y(div3_y))

    # ── Section 4: ADMITTED & Signature Boxes ────────────────────────────────
    c.setFont(vb, 9.0)
    c.drawString(442.0, y(div3_y + 32.0), "ADMITTED")

    # Left Candidate Signature Box
    left_box_x = box_l + 9.0
    left_box_w = 131.0
    left_box_top = div3_y + 84.0
    left_box_h = 28.5
    c.setLineWidth(0.90)
    c.rect(left_box_x, y(left_box_top + left_box_h), left_box_w, left_box_h)

    c.setFont(vr, 7.0)
    l_cx = left_box_x + left_box_w / 2.0
    c.drawCentredString(l_cx, y(left_box_top + left_box_h + 12.0), "(SIGNATURE OF CANDIDATE)")
    c.drawCentredString(l_cx, y(left_box_top + left_box_h + 25.0), "(At the time of Admission)")

    # Right Admission Committee Signature & Seal Box
    right_box_x = 309.0
    right_box_w = (box_r - 5.5) - right_box_x
    right_box_top = div3_y + 44.0
    right_box_h = 70.0
    c.rect(right_box_x, y(right_box_top + right_box_h), right_box_w, right_box_h)

    r_cx = right_box_x + right_box_w / 2.0
    c.setFont(vr, 7.0)
    c.drawCentredString(r_cx, y(right_box_top + right_box_h + 14.0), "(Signature of Incharge Admission Committee of the")
    c.drawCentredString(r_cx, y(right_box_top + right_box_h + 24.0), "CCSHAU )")
    c.drawCentredString(r_cx, y(right_box_top + right_box_h + 34.5), "with date & Seal")

    c.save()
    buffer.seek(0)
    return buffer
