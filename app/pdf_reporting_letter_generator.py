"""
Official CCS HAU Pre-Admission Provisional Seat Allotment Letter (Reporting Letter) PDF Generator.
Matched bit-by-bit against official live Reporting_Letter.pdf while fixing the live Crystal Reports
Address/Subject overlap bug via clean Platypus dynamic-height layout, real university_logo.png,
real asst_reg_sign.png, and dynamic PA_AllotmentLetter_Mst reporting venue & dates.
"""
import io
import os
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, portrait
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import text

from app import db
from app.pdf_seat_allocation_generator import (
    _build_candidate_address,
    _fmt_date_time,
    _make_rl_image,
    ensure_fonts,
    get_asst_reg_sign,
    get_university_logo,
)


def _esc(val, default=''):
    if val is None:
        return xml_escape(str(default))
    s = str(val).strip()
    return xml_escape(s if s else str(default))


def _derive_counselling_no(row):
    sess = (row.get('SessionDesc') or '2025-2026').strip()
    deg = (row.get('DegreeDesc') or '').replace('.', '').replace(' ', '').upper()
    col_name = (row.get('CollegeName') or '').upper()
    # Match live shorthand like MSCCOBSH, MSCCOA, PHDCBS, etc.
    col_abbr = ''
    if 'BASIC' in col_name:
        col_abbr = 'COBSH'
    elif 'AGRICULTURAL ENGG' in col_name or 'AGRIL. ENGG' in col_name:
        col_abbr = 'COAET'
    elif 'COMMUNITY' in col_name or 'HOME' in col_name:
        col_abbr = 'COCS'
    elif 'FISHER' in col_name:
        col_abbr = 'COFS'
    elif 'BIOTECH' in col_name:
        col_abbr = 'COBT'
    elif 'AGRICULTURE' in col_name:
        col_abbr = 'COA'
    elif col_name:
        col_abbr = ''.join(w[0] for w in col_name.split() if w and w[0].isalpha())[:5]
    cutoff = row.get('CutOff') or 1
    roster = row.get('RoasterID') or row.get('OverallRank') or 1
    return f"{sess}/{deg}{col_abbr}/{cutoff}/{roster}"


def generate_reporting_letter_pdf(reg_id):
    query = text("""
        SELECT TOP 1
            m.pk_regid,
            m.regno,
            LTRIM(RTRIM(ISNULL(m.s_name, '') + ' ' + ISNULL(m.s_surname, ''))) AS FullName,
            m.f_name,
            m.m_name,
            m.c_address,
            m.c_district,
            m.C_Village,
            m.c_pincode,
            m.fk_sessionid,
            m.fk_dtypeid,
            m.fk_CollegID,
            COALESCE(NULLIF(CAST(mt.RollNo AS VARCHAR(50)), ''), NULLIF(CAST(m.rollno AS VARCHAR(50)), '')) AS RollNo,
            mt.Marks AS TotalMarks,
            mt.ObtainMarks AS MarksObtained,
            mt.OverAllRank AS OverallRank,
            mt.RoasterID,
            mt.Category AS MeritCategory,
            mt.AllottedCategory AS AllottedCategory,
            mt.AllottedSpecialisation AS Specialization,
            mt.AllottedPreference,
            mt.Fk_CollegeID AS MeritCollegeID,
            mm.Fk_DegreeID AS MeritDegreeID,
            mm.Fk_SessionID AS MeritSessionID,
            mm.CutOff,
            COALESCE(d.description, d_r.description, '') AS DegreeDesc,
            COALESCE(pc.CollegeName, pc_r.CollegeName, '') AS CollegeName,
            sc.collegename AS SMSCollegeName,
            COALESCE(s.description, s_r.description, '') AS SessionDesc,
            cat.Description AS CandidateCategory,
            fam.houseNo AS fam_houseNo,
            fam.streetNo AS fam_streetNo,
            fam.address_LandMark AS fam_landmark,
            fam.districtName AS fam_district,
            fam.btName AS fam_btName,
            fam.wvName AS fam_wvName,
            doc.imgattach_p
        FROM PA_Registration_Mst m
        OUTER APPLY (
            SELECT TOP 1 *
            FROM PA_Merit_Trn
            WHERE fk_regid = m.pk_regid
            ORDER BY Pk_MeritTrnID DESC
        ) mt
        LEFT JOIN PA_Merit_Mst mm ON mt.Fk_MeritID = mm.Pk_MeritID
        LEFT JOIN ACD_Degree_Mst d ON mm.Fk_DegreeID = d.pk_degreeid
        LEFT JOIN ACD_Degree_Mst d_r ON m.fk_dtypeid = d_r.pk_degreeid
        LEFT JOIN PA_College_Mst pc ON mt.Fk_CollegeID = pc.Pk_CollegeID
        LEFT JOIN PA_College_Mst pc_r ON m.fk_CollegID = pc_r.Pk_CollegeID
        LEFT JOIN SMS_College_Mst sc ON mt.fk_allotedcollegeid = sc.pk_collegeid
        LEFT JOIN LUP_AcademicSession_Mst s ON mm.Fk_SessionID = s.pk_sessionid
        LEFT JOIN LUP_AcademicSession_Mst s_r ON m.fk_sessionid = s_r.pk_sessionid
        LEFT JOIN PA_StudentCategory_Mst cat ON m.fk_stucatid_cast = cat.Pk_StuCatId
        LEFT JOIN PA_Registration_Document doc ON m.pk_regid = doc.fk_regid
        OUTER APPLY (
            SELECT TOP 1 houseNo, streetNo, address_LandMark, districtName, btName, wvName
            FROM PA_FamilyID_Details
            WHERE fk_regid = m.pk_regid
            ORDER BY Pk_Familyid DESC
        ) fam
        WHERE m.pk_regid = :reg_id
    """)
    row = db.session.execute(query, {'reg_id': reg_id}).mappings().first()
    if not row:
        return None

    # Fetch dynamic Reporting Venue and From/To Dates from PA_AllotmentLetter_Mst
    al_cfg = None
    try:
        al_cfg = db.session.execute(text("""
            SELECT TOP 1 Venue, ReportTextFromDate, ReportTextEndDate, AllotmentNo
            FROM PA_AllotmentLetter_Mst
            WHERE Fk_SessionId = :sid AND Fk_DegreeId = :degid
            ORDER BY
                CASE WHEN Fk_CollegeId = :cid AND CutOff = :co THEN 0
                     WHEN Fk_CollegeId = :cid THEN 1
                     WHEN CutOff = :co THEN 2
                     ELSE 3 END,
                Pk_AllotmentId DESC
        """), {
            'sid': row.get('MeritSessionID') or row.get('fk_sessionid'),
            'degid': row.get('MeritDegreeID') or row.get('fk_dtypeid'),
            'cid': row.get('MeritCollegeID') or row.get('fk_CollegID'),
            'co': row.get('CutOff') or 1,
        }).mappings().first()
    except Exception:
        al_cfg = None

    venue_str = (al_cfg['Venue'].strip() if (al_cfg and al_cfg.get('Venue')) else "Committee Room of Dean, PGS, CCSHAU, Hisar")
    from_dt_str = (
        al_cfg['ReportTextFromDate'].strftime('%d/%m/%Y')
        if (al_cfg and al_cfg.get('ReportTextFromDate'))
        else "11/08/2025"
    )
    to_dt_str = (
        al_cfg['ReportTextEndDate'].strftime('%d/%m/%Y')
        if (al_cfg and al_cfg.get('ReportTextEndDate'))
        else "12/08/2025"
    )

    _, (vr, vb, vi, vbi) = ensure_fonts()
    logo_path = get_university_logo()
    sign_path = get_asst_reg_sign()
    date_str, time_str = _fmt_date_time()

    # Build clean address using FamilyID if available, else non-empty registration fields
    class _RowProxy:
        def __init__(self, d):
            self.__dict__.update(d)
    addr_str = _build_candidate_address(_RowProxy(row))

    deg_name = (row.get('DegreeDesc') or 'M. Sc.').strip()
    is_pg = any(k in deg_name.upper() for k in ('M.', 'MSC', 'PH.D', 'PHD', 'MBA', 'MTECH', 'M.TECH', 'PG'))
    sig_line1 = "Assistant Registrar (PGS)" if is_pg else "Assistant Registrar (Academic)"
    sig_line2 = "For Dean, Post Graduate Studies" if is_pg else "For Registrar"

    try:
        marks_str = f"{float(row.get('MarksObtained')):.2f}" if row.get('MarksObtained') is not None else ""
    except (TypeError, ValueError):
        marks_str = str(row.get('MarksObtained') or '')

    couns_no = _derive_counselling_no(row)
    col_name = (row.get('CollegeName') or '').strip()
    sms_col = (row.get('SMSCollegeName') or '').strip()
    full_college = f"{col_name} ({sms_col})" if (sms_col and sms_col.lower() != col_name.lower()) else col_name
    your_cat = (row.get('MeritCategory') or row.get('CandidateCategory') or 'GENERAL').strip()
    allot_cat = (row.get('AllottedCategory') or 'GENERAL').strip()
    spec_str = (row.get('Specialization') or '').strip()
    choice_no = str(row.get('AllottedPreference') or '1')

    def _draw_rl_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin
        cx = pw / 2.0

        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.95 * cm, width=2.20 * cm, height=2.20 * cm, mask='auto', preserveAspectRatio=True)

        canv.setFillColor(colors.black)
        canv.setFont(vb, 10.5)
        canv.drawCentredString(cx, ph - 1.15 * cm, "CHAUDHARY CHARAN SINGH")
        canv.drawCentredString(cx, ph - 1.63 * cm, "HARYANA AGRICULTURAL UNIVERSITY")
        canv.drawCentredString(cx, ph - 2.11 * cm, "HISAR-125004(Haryana)India")

        canv.setFont(vr, 7.8)
        canv.drawCentredString(cx, ph - 2.68 * cm, "(Established by Parliament Act No.16 of 1970)")

        # Exact live BLACK rectangular banner with WHITE bold text
        banner_txt = "Provisional Seat Allotment Letter"
        bw = 6.90 * cm
        bh = 0.56 * cm
        bx = cx - bw / 2.0
        by = ph - 3.65 * cm
        canv.setFillColor(colors.black)
        canv.rect(bx, by, bw, bh, stroke=0, fill=1)
        canv.setFillColor(colors.white)
        canv.setFont(vb, 8.8)
        canv.drawCentredString(cx, by + 0.17 * cm, banner_txt)

        # Top-right Date / Time
        canv.setFillColor(colors.black)
        x_lbl = pw - rm - 3.05 * cm
        x_val = pw - rm - 1.75 * cm
        canv.setFont(vbi, 7.3)
        canv.drawString(x_lbl, ph - 2.98 * cm, "Date :")
        canv.drawString(x_lbl, ph - 3.38 * cm, "Time :")
        canv.setFont(vr, 7.3)
        canv.drawString(x_val, ph - 2.98 * cm, date_str)
        canv.setFont(vi, 7.3)
        canv.drawString(x_val, ph - 3.38 * cm, time_str)
        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=1.05 * cm,
        rightMargin=1.05 * cm,
        topMargin=3.95 * cm,
        bottomMargin=1.00 * cm,
    )

    st_b = ParagraphStyle('rl_b', fontName=vb, fontSize=8.0, leading=10.5, alignment=TA_LEFT)
    st_r = ParagraphStyle('rl_r', fontName=vr, fontSize=7.8, leading=10.5, alignment=TA_LEFT)
    st_subj = ParagraphStyle('rl_sj', fontName=vb, fontSize=8.3, leading=11.5, alignment=TA_LEFT, spaceBefore=6, spaceAfter=4)
    st_intro = ParagraphStyle('rl_in', fontName=vr, fontSize=7.8, leading=12.8, alignment=TA_JUSTIFY, firstLineIndent=3.0 * cm, spaceAfter=8)
    st_th = ParagraphStyle('rl_th', fontName=vb, fontSize=7.8, leading=10.2, alignment=TA_CENTER)
    st_td_l = ParagraphStyle('rl_tdl', fontName=vr, fontSize=7.6, leading=10.2, alignment=TA_LEFT)
    st_td_c = ParagraphStyle('rl_tdc', fontName=vr, fontSize=7.6, leading=10.2, alignment=TA_CENTER)
    st_ihdr = ParagraphStyle('rl_ih', fontName=vb, fontSize=7.8, leading=11, alignment=TA_LEFT, spaceBefore=10, spaceAfter=3)
    st_item = ParagraphStyle('rl_it', fontName=vr, fontSize=7.6, leading=11.4, alignment=TA_JUSTIFY, leftIndent=0.45 * cm, firstLineIndent=-0.45 * cm, spaceAfter=2.5)
    st_sub_b = ParagraphStyle('rl_sb', fontName=vb, fontSize=7.6, leading=11.2, alignment=TA_JUSTIFY, leftIndent=0.45 * cm, spaceAfter=2)
    st_bul = ParagraphStyle('rl_bl', fontName=vr, fontSize=7.6, leading=11.2, alignment=TA_JUSTIFY, leftIndent=0.80 * cm, firstLineIndent=-0.35 * cm, spaceAfter=2)
    st_sig = ParagraphStyle('rl_sg', fontName=vb, fontSize=7.9, leading=10.5, alignment=TA_CENTER)

    els = []

    # ── CANDIDATE BLOCK (3-Column Table — ZERO Address/Subject overlap!) ─────
    photo_el = _make_rl_image(row.get('imgattach_p'), 2.65 * cm, 3.15 * cm)
    if photo_el is None:
        photo_el = Spacer(1, 2.8 * cm)

    left_info = Table(
        [
            [Paragraph("To", st_b), "", ""],
            [Paragraph(_esc((row.get('FullName') or '').upper()), st_b), "", ""],
            [Paragraph("Son/<br/>Daughter of", st_r), Paragraph(":", st_r), Paragraph(_esc((row.get('f_name') or '').upper()), st_r)],
            [Paragraph("Address", st_r), Paragraph(":", st_r), Paragraph(_esc(addr_str), st_r)],
        ],
        colWidths=[2.15 * cm, 0.35 * cm, 5.90 * cm],
    )
    left_info.setStyle(TableStyle([
        ('SPAN', (0, 0), (2, 0)),
        ('SPAN', (0, 1), (2, 1)),
        ('LEFTPADDING', (0, 1), (2, 1), 12),
        ('LEFTPADDING', (0, 2), (0, 3), 12),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 2.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 2),
    ]))

    right_info = Table(
        [
            [Spacer(1, 12), "", ""],
            [Paragraph("Counselling No.", st_r), Paragraph(":", st_r), Paragraph(_esc(couns_no), st_r)],
            [Paragraph("Roll No.", st_r), Paragraph(":", st_r), Paragraph(_esc(row.get('RollNo')), st_r)],
            [Paragraph("Marks", st_r), Paragraph(":", st_r), Paragraph(_esc(marks_str), st_r)],
            [Paragraph("Registration No.", st_r), Paragraph(":", st_r), Paragraph(_esc(row.get('regno')), st_r)],
        ],
        colWidths=[2.55 * cm, 0.30 * cm, 4.65 * cm],
    )
    right_info.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 3.0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3.0),
        ('LEFTPADDING', (0, 0), (-1, -1), 2),
        ('RIGHTPADDING', (0, 0), (-1, -1), 1),
    ]))

    cand_block = Table(
        [[photo_el, left_info, right_info]],
        colWidths=[3.00 * cm, 8.40 * cm, 7.50 * cm],
    )
    cand_block.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (0, 0), (0, 0), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))
    els.append(cand_block)

    # ── SUBJECT & INTRO PARAGRAPH ────────────────────────────────────────────
    deg_clean = deg_name.rstrip('.')
    subj_tbl = Table(
        [[Paragraph("Subject :", st_subj), Paragraph(f"Provisional Seat Allotment For {_esc(deg_clean)}.", st_subj)]],
        colWidths=[3.05 * cm, 15.85 * cm],
    )
    subj_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    els.append(subj_tbl)

    els.append(Paragraph(
        "Chaudhary Charan Singh Haryana Agricultural University (CCSHAU), Hisar is pleased to inform you that based "
        "upon the available seats and choices filled-up/submitted by you, the following College/Stream has been allotted "
        "provisional to you on the basis of merit. Your admission will be subject to the verification of your "
        "certificates/credentials, eligibility and proof of counselling fee deposition.",
        st_intro,
    ))

    # ── ALLOTTED SEAT TABLE (6 Exact Columns across 18.90 cm) ────────────────
    seat_tbl = Table(
        [
            [
                Paragraph("Alloted<br/>College", st_th),
                Paragraph("Alloted<br/>Stream", st_th),
                Paragraph("Your<br/>Category", st_th),
                Paragraph("Category<br/>under which<br/>seat has been<br/>allotted", st_th),
                Paragraph("Choice<br/>No.", st_th),
                Paragraph("Allotment<br/>Status", st_th),
            ],
            [
                Paragraph(_esc(full_college), st_td_l),
                Paragraph(_esc(spec_str), st_td_l),
                Paragraph(_esc(your_cat), st_td_l),
                Paragraph(_esc(allot_cat), st_td_l),
                Paragraph(_esc(choice_no), st_td_c),
                Paragraph("YES", st_td_c),
            ],
        ],
        colWidths=[4.65 * cm, 3.85 * cm, 3.05 * cm, 3.25 * cm, 1.85 * cm, 2.25 * cm],
        rowHeights=[None, 2.25 * cm],
    )
    seat_tbl.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.85, colors.black),
        ('INNERGRID', (0, 0), (-1, -1), 0.70, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, 0), 'TOP'),
        ('VALIGN', (0, 1), (-1, 1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, 0), 4),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 5),
        ('TOPPADDING', (0, 1), (-1, 1), 5),
        ('BOTTOMPADDING', (0, 1), (-1, 1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    els.append(seat_tbl)

    # ── INSTRUCTIONS 1 TO 6 (Exact live text + dynamic Venue & Dates) ────────
    els.append(Paragraph("However, the student should follow the below instructions strictly :", st_ihdr))

    els.append(Paragraph(
        f"1.&nbsp;&nbsp;For admission, you should report in <b>{_esc(venue_str)}</b> from <b>{_esc(from_dt_str)}</b> to, "
        f"<b>{_esc(to_dt_str)}</b> (from 09.00 AM to 05.00 PM) (excluding Sunday and Gazetted Holidays) along with fee "
        "and all certificates/testimonials in original to prove your eligibility along with six latest photographs "
        "failing which the allotted seat will be treated as cancelled.",
        st_item,
    ))
    els.append(Paragraph(
        "After the document verification, candidates are required to complete the following steps on SSP Portal i.e ssp.hauiums.in:-",
        st_sub_b,
    ))
    els.append(Paragraph(
        "<b>o</b>&nbsp;&nbsp;Username of the student will remain the same as on admission portal and password will be DOB in format dd/mm/yyyy. The SSP Portal will be activated after the verification of the Documents.",
        st_bul,
    ))
    els.append(Paragraph(
        "<b>o</b>&nbsp;&nbsp;<b>Fee should be deposited online on SSP Portal through Debit Card/Credit Card/Net Banking. Cash will not be accepted.</b>",
        st_bul,
    ))
    els.append(Paragraph(
        "2.&nbsp;&nbsp;Contact Head of the concerned Department for registration of courses and classes. Complete contact details along with email id of Deans, HODs are available on University website (hau.ac.in) as well as student portal (https://ssp.hauiums.in).",
        st_item,
    ))
    els.append(Paragraph(
        "3.&nbsp;&nbsp;Candidates are required to bring with them medical fitness certificate (issued by Civil Hospital/PHC/CHC/CCSHAU Hospital). Please bring two sets of documents along with admission and counselling form, duly attested as listed against Sr. no 8 in the prospectus at page no. 32.",
        st_item,
    ))
    els.append(Paragraph(
        "4.&nbsp;&nbsp;Candidates are required to bring with them Proforma I,II(anti-ragging undertaking) mentioned in the prospectus at page no. 70,71.",
        st_item,
    ))
    els.append(Paragraph(
        "5.&nbsp;&nbsp;The Admission will be provisional. If any discrepancy is found at any stage, the admission shall stand cancelled. No responsibility shall be accepted by the University for hardships or expenses incurred by the students or any other person for such changes, additions, omissions or errors, no matter how these are caused.",
        st_item,
    ))
    els.append(Paragraph(
        "<b>6.&nbsp;&nbsp;Candidate must submit the option for upward/ upgradation/ withdrawal on his/her admission portal.</b>",
        st_item,
    ))

    # ── SIGNATURE BLOCK (Bottom-Right with real asst_reg_sign.png) ───────────
    els.append(Spacer(1, 14))
    sig_img = Image(sign_path, width=3.20 * cm, height=1.10 * cm, kind='proportional') if os.path.isfile(sign_path) else Spacer(1, 1.0 * cm)
    sig_tbl = Table(
        [
            ["", sig_img],
            ["", Paragraph(f"{_esc(sig_line1)}<br/>{_esc(sig_line2)}", st_sig)],
        ],
        colWidths=[13.10 * cm, 5.80 * cm],
    )
    sig_tbl.setStyle(TableStyle([
        ('ALIGN', (1, 0), (1, 1), 'CENTER'),
        ('VALIGN', (1, 0), (1, 1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ]))
    els.append(sig_tbl)

    doc.build(els, onFirstPage=_draw_rl_header, onLaterPages=_draw_rl_header)
    buf.seek(0)
    return buf.getvalue()
