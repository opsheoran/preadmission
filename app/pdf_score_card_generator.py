"""
Official CCS HAU Pre-Admission Score Card PDF Generator.
Matched bit-by-bit against official live Score_Card.pdf using Windows TrueType Verdana,
university_logo.png, hindi_name.png, unified Applicant + shaded Result table, clickable links, and Page 1 of 1.
"""
import io
import os
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4, portrait
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import text

from app import db
from app.pdf_seat_allocation_generator import (
    _make_numbered_canvas,
    ensure_fonts,
    get_hindi_banner,
    get_university_logo,
)


def _esc(val, default=''):
    if val is None:
        return xml_escape(str(default))
    s = str(val).strip()
    return xml_escape(s if s else str(default))


def _fmt_rank(rank_val, count_val, fallback='NA'):
    if rank_val is None or str(rank_val).strip() in ('', '0', 'None'):
        return fallback
    r_str = str(rank_val).strip()
    try:
        cnt = int(count_val or 0)
        if cnt > 1:
            return f"{r_str}({cnt})"
    except Exception:
        pass
    return r_str


def generate_score_card_pdf(reg_id):
    query = text("""
        SELECT TOP 1
            m.pk_regid,
            m.regno,
            LTRIM(RTRIM(ISNULL(m.s_name, '') + ' ' + ISNULL(m.s_surname, ''))) AS FullName,
            m.f_name,
            m.m_name,
            COALESCE(NULLIF(CAST(m.rollno AS VARCHAR(50)), ''), NULLIF(CAST(sa.RollNo AS VARCHAR(50)), ''), NULLIF(CAST(mt.RollNo AS VARCHAR(50)), '')) AS RollNo,
            COALESCE(mt.Marks, cm.marks, 100.00) AS TotalMarks,
            COALESCE(mt.ObtainMarks, cm.ObtainMarks) AS MarksObtained,
            mt.OverAllRank AS MeritOverallRank,
            cm.overallR AS CmOverallRank,
            cm.overallRcount AS CmOverallCount,
            cm.Categoryrank AS CmCategoryRank,
            cm.Categoryrankcount AS CmCategoryCount,
            COALESCE(NULLIF(mt.Category, ''), cat.Description, 'GENERAL') AS Category,
            COALESCE(NULLIF(mt.AllottedSpecialisation, ''), sp.Specialization, '') AS Specialization,
            COALESCE(d_m.description, d_r.description, '') AS DegreeDesc,
            COALESCE(pc_m.CollegeName, pc_r.CollegeName, '') AS CollegeName,
            COALESCE(s_m.description, s_r.description, '') AS SessionDesc,
            et.Dated AS ExamDate,
            et.Remarks AS EtRemarks,
            et.Description AS EtDesc,
            (
                SELECT TOP 1 cfg.DateofExam
                FROM PAD_AdmitCard_Config cfg
                WHERE cfg.Fk_SessionId = m.fk_sessionid
                  AND (sa.Fk_ETID IS NULL OR cfg.Fk_ETID = sa.Fk_ETID)
                ORDER BY CASE WHEN cfg.Fk_DegreeId = m.fk_dtypeid THEN 0 ELSE 1 END
            ) AS ConfigExamDate
        FROM PA_Registration_Mst m
        OUTER APPLY (
            SELECT TOP 1 *
            FROM PA_Merit_Trn
            WHERE fk_regid = m.pk_regid
            ORDER BY Pk_MeritTrnID DESC
        ) mt
        LEFT JOIN PA_Merit_Mst mm ON mt.Fk_MeritID = mm.Pk_MeritID
        LEFT JOIN ACD_Degree_Mst d_m ON mm.Fk_DegreeID = d_m.pk_degreeid
        LEFT JOIN ACD_Degree_Mst d_r ON m.fk_dtypeid = d_r.pk_degreeid
        LEFT JOIN PA_College_Mst pc_m ON mt.Fk_CollegeID = pc_m.Pk_CollegeID
        LEFT JOIN PA_College_Mst pc_r ON m.fk_CollegID = pc_r.Pk_CollegeID
        LEFT JOIN LUP_AcademicSession_Mst s_m ON mm.Fk_SessionID = s_m.pk_sessionid
        LEFT JOIN LUP_AcademicSession_Mst s_r ON m.fk_sessionid = s_r.pk_sessionid
        LEFT JOIN PA_StudentCategory_Mst cat ON m.fk_stucatid_cast = cat.Pk_StuCatId
        LEFT JOIN PA_Specialization_mst sp ON m.fk_SId = sp.Pk_SID
        OUTER APPLY (
            SELECT TOP 1 *
            FROM PA_SeatAllotment_Details
            WHERE fk_regid = m.pk_regid
            ORDER BY Pk_Id DESC
        ) sa
        LEFT JOIN PA_ET_Master et ON sa.Fk_ETID = et.Pk_ETID
        OUTER APPLY (
            SELECT TOP 1 *
            FROM PA_Candidate_Marks
            WHERE (RollNo = COALESCE(CAST(m.rollno AS VARCHAR(50)), CAST(sa.RollNo AS VARCHAR(50))) OR fk_regid = m.pk_regid)
              AND (fk_sessionid = m.fk_sessionid OR fk_sessionid IS NULL)
            ORDER BY pk_Cmarksid DESC
        ) cm
        WHERE m.pk_regid = :reg_id
    """)
    row = db.session.execute(query, {'reg_id': reg_id}).mappings().first()
    if not row:
        return None

    _, (vr, vb, vi, vbi) = ensure_fonts()
    logo_path = get_university_logo()
    hindi_path = get_hindi_banner()

    # Build Course Description line matching live:
    # "Entrance Test for Admission to Ph.D. (College of Basic Sciences & Humanities) (Zoology) Course"
    deg = (row.get('DegreeDesc') or '').strip()
    col = (row.get('CollegeName') or '').strip()
    spec = (row.get('Specialization') or '').strip()
    course_parts = [deg] if deg else []
    if col:
        course_parts.append(f"({col})")
    if spec:
        course_parts.append(f"({spec})")
    course_desc = f"Entrance Test for Admission to {' '.join(course_parts)} Course".strip()

    # Exam Date (dd.mm.yyyy)
    ex_dt = row.get('ExamDate') or row.get('ConfigExamDate')
    if ex_dt:
        date_str = ex_dt.strftime('%d.%m.%Y') if hasattr(ex_dt, 'strftime') else str(ex_dt)
    else:
        date_str = datetime.now().strftime('%d.%m.%Y')

    # ET short label for Note (e.g., ET-V, ET-I)
    et_short = (row.get('EtRemarks') or '').strip()
    if not et_short and row.get('EtDesc'):
        et_short = str(row['EtDesc']).split('(')[0].strip()
    if not et_short:
        et_short = 'ET'

    # Marks & Ranks
    try:
        total_marks = f"{float(row.get('TotalMarks') or 100.0):.2f}"
    except (TypeError, ValueError):
        total_marks = str(row.get('TotalMarks') or '100.00')

    try:
        marks_obtained = f"{float(row.get('MarksObtained')):.2f}" if row.get('MarksObtained') is not None else "0.00"
    except (TypeError, ValueError):
        marks_obtained = str(row.get('MarksObtained') or '0.00')

    if row.get('MeritOverallRank') is not None:
        overall_rank = _fmt_rank(row.get('MeritOverallRank'), row.get('CmOverallCount'), 'NA')
        cat_rank = _fmt_rank(row.get('CmCategoryRank'), row.get('CmCategoryCount'), '-')
    elif row.get('CmOverallRank') is not None:
        overall_rank = _fmt_rank(row.get('CmOverallRank'), row.get('CmOverallCount'), 'NA')
        cat_rank = _fmt_rank(row.get('CmCategoryRank'), row.get('CmCategoryCount'), '-')
    else:
        overall_rank = 'NA'
        cat_rank = '-'

    def _draw_sc_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        cx = pw / 2.0

        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm, ph - 2.95 * cm, width=2.20 * cm, height=2.20 * cm, mask='auto', preserveAspectRatio=True)

        if os.path.isfile(hindi_path):
            hw = 12.2 * cm
            hh = hw * (37.0 / 497.0)
            canv.drawImage(hindi_path, cx - hw / 2.0 + 0.35 * cm, ph - 1.65 * cm, width=hw, height=hh, mask='auto', preserveAspectRatio=True)

        canv.setFillColor(colors.black)
        canv.setFont(vb, 13.0)
        canv.drawCentredString(cx + 0.25 * cm, ph - 2.65 * cm, "Score Card")
        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=1.15 * cm,
        rightMargin=1.15 * cm,
        topMargin=3.15 * cm,
        bottomMargin=1.40 * cm,
    )

    st_course = ParagraphStyle('sc_crs', fontName=vb, fontSize=8.6, leading=11.5, alignment=TA_CENTER, spaceAfter=10)
    st_held = ParagraphStyle('sc_hld', fontName=vb, fontSize=8.6, leading=11.5, alignment=TA_CENTER, spaceAfter=6)
    st_topnote = ParagraphStyle('sc_tn', fontName=vb, fontSize=8.4, leading=11, alignment=TA_LEFT, spaceAfter=4)
    st_lbl = ParagraphStyle('sc_lb', fontName=vb, fontSize=8.6, leading=11.5, alignment=TA_LEFT)
    st_val = ParagraphStyle('sc_vl', fontName=vr, fontSize=8.8, leading=11.5, alignment=TA_LEFT)
    st_res = ParagraphStyle('sc_rs', fontName=vb, fontSize=10.5, leading=13, alignment=TA_CENTER)
    st_note = ParagraphStyle('sc_nt', fontName=vr, fontSize=8.4, leading=13.2, alignment=TA_JUSTIFY, spaceBefore=14, spaceAfter=8)
    st_note2 = ParagraphStyle('sc_nt2', fontName=vr, fontSize=8.4, leading=13.2, alignment=TA_JUSTIFY, spaceBefore=4)

    els = [
        Paragraph(_esc(course_desc), st_course),
        Paragraph(f"Held On - {_esc(date_str)}", st_held),
        Paragraph("Note: Kindly bring the copy of result at the time of Counselling.", st_topnote),
    ]

    # Unified 2-column table (18.70 cm usable width) with shaded full-width 'Result' divider row
    table_data = [
        [Paragraph("Application Id", st_lbl), Paragraph(_esc(row.get('regno')), st_val)],
        [Paragraph("Applicant's Name", st_lbl), Paragraph(_esc((row.get('FullName') or '').upper()), st_val)],
        [Paragraph("Father's Name", st_lbl), Paragraph(_esc((row.get('f_name') or '').upper()), st_val)],
        [Paragraph("Mother's Name", st_lbl), Paragraph(_esc((row.get('m_name') or '').upper()), st_val)],
        [Paragraph("Roll No.", st_lbl), Paragraph(_esc(row.get('RollNo')), st_val)],
        [Paragraph("Category", st_lbl), Paragraph(_esc(row.get('Category')), st_val)],
        [Paragraph("Result", st_res), ""],
        [Paragraph("Total Marks", st_lbl), Paragraph(_esc(total_marks), st_val)],
        [Paragraph("Marks Obtained", st_lbl), Paragraph(_esc(marks_obtained), st_val)],
        [Paragraph("OverAll Rank", st_lbl), Paragraph(_esc(overall_rank), st_val)],
        [Paragraph("Category Rank", st_lbl), Paragraph(_esc(cat_rank), st_val)],
    ]

    t = Table(table_data, colWidths=[6.15 * cm, 12.55 * cm])
    t.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.70, colors.black),
        ('INNERGRID', (0, 0), (-1, -1), 0.55, colors.black),
        ('SPAN', (0, 6), (1, 6)),
        ('BACKGROUND', (0, 6), (1, 6), colors.HexColor('#C0C0C0')),
        ('ALIGN', (0, 6), (1, 6), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, 5), 4.2),
        ('BOTTOMPADDING', (0, 0), (-1, 5), 4.2),
        ('TOPPADDING', (0, 6), (1, 6), 4.5),
        ('BOTTOMPADDING', (0, 6), (1, 6), 4.5),
        ('TOPPADDING', (0, 7), (-1, 10), 5.0),
        ('BOTTOMPADDING', (0, 7), (-1, 10), 5.0),
        ('LEFTPADDING', (0, 0), (-1, -1), 5.0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5.0),
    ]))
    els.append(t)

    els.append(Paragraph(
        f"<b>Note :</b>&nbsp;&nbsp;Rank number of those who have qualified the {_esc(et_short)} has been indicated against each. "
        "Figure in brackets indicates number of candidates obtaining same marks. For example 2(3) indicates that there "
        "are 3 candidates at Rank 2 and thus next candidates on merit has been given rank 5. Rank indicated above is "
        "tentative and final rank will be decided at time of counseling subject to verification of documents as per "
        "rule laid down in the prospectus.",
        st_note,
    ))

    els.append(Paragraph(
        "Admission will be made through online counseling only. Candidates are required to register for counseling "
        "and follow the admission/counseling procedure given in prospectus for online counseling at University website "
        'i.e. <a href="http://www.hau.ac.in/" color="#0000EE"><u>http://www.hau.ac.in/</u></a> , '
        '<a href="http://admissions.hau.ac.in/" color="#0000EE"><u>http://admissions.hau.ac.in/</u></a>.',
        st_note2,
    ))

    doc.build(
        els,
        onFirstPage=_draw_sc_header,
        onLaterPages=_draw_sc_header,
        canvasmaker=_make_numbered_canvas(font_name=vr, font_size=8.8, right_margin_cm=3.20, bottom_cm=0.95),
    )
    buf.seek(0)
    return buf.getvalue()
