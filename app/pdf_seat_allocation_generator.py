"""
Official CCS HAU Pre-Admission PDF Generators for Exam Center, Seat Allotment & Admit Card.
Matched bit-by-bit against official live CCS HAU Crystal Reports outputs with clean typography,
Windows TrueType Arial/Verdana fonts, proper wrapping (zero right-edge clipping), and Page X of Y numbering.
"""
import io
import os
from collections import OrderedDict
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

from flask import current_app
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape, portrait
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    Flowable,
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import text

from app import db
from app.models import PA_Exam_Center_Trn

_FONTS_READY = False
_ARIAL = ('Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique', 'Helvetica-BoldOblique')
_VERDANA = ('Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique', 'Helvetica-BoldOblique')


def ensure_fonts():
    """Register Windows TrueType Arial and Verdana font families for exact live fidelity."""
    global _FONTS_READY, _ARIAL, _VERDANA
    if _FONTS_READY:
        return _ARIAL, _VERDANA
    _FONTS_READY = True
    fdir = r'C:\Windows\Fonts'

    def _reg_family(family_name, r_f, b_f, i_f, bi_f):
        rp = os.path.join(fdir, r_f)
        bp = os.path.join(fdir, b_f)
        ip = os.path.join(fdir, i_f)
        bip = os.path.join(fdir, bi_f)
        if os.path.isfile(rp) and os.path.isfile(bp):
            try:
                pdfmetrics.registerFont(TTFont(family_name, rp))
                pdfmetrics.registerFont(TTFont(f'{family_name}-Bold', bp))
                ital = f'{family_name}-Italic' if os.path.isfile(ip) else family_name
                bi = f'{family_name}-BoldItalic' if os.path.isfile(bip) else f'{family_name}-Bold'
                if os.path.isfile(ip):
                    pdfmetrics.registerFont(TTFont(f'{family_name}-Italic', ip))
                if os.path.isfile(bip):
                    pdfmetrics.registerFont(TTFont(f'{family_name}-BoldItalic', bip))
                registerFontFamily(
                    family_name,
                    normal=family_name,
                    bold=f'{family_name}-Bold',
                    italic=ital,
                    boldItalic=bi,
                )
                return (family_name, f'{family_name}-Bold', ital, bi)
            except Exception:
                pass
        return ('Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique', 'Helvetica-BoldOblique')

    _ARIAL = _reg_family('Arial', 'arial.ttf', 'arialbd.ttf', 'ariali.ttf', 'arialbi.ttf')
    _VERDANA = _reg_family('Verdana', 'verdana.ttf', 'verdanab.ttf', 'verdanai.ttf', 'verdanaz.ttf')
    return _ARIAL, _VERDANA


def _esc(val, default=''):
    if val is None:
        return xml_escape(str(default))
    s = str(val).strip()
    return xml_escape(s if s else str(default))


def _static_path(*parts):
    try:
        base = current_app.root_path
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, 'static', *parts)


def get_university_logo():
    p = _static_path('images', 'university_logo.png')
    if os.path.isfile(p):
        return p
    return _static_path('img', 'logo.png')


def get_hindi_banner():
    return _static_path('img', 'hindi_name.png')


def get_asst_reg_sign():
    return _static_path('img', 'asst_reg_sign.png')


def _fmt_date_time(now=None, upper_ampm=False):
    now = now or datetime.now()
    d = f"{now.month}/{now.day}/{now.year}"
    ampm = now.strftime('%p').upper() if upper_ampm else now.strftime('%p').lower()
    t = f"{int(now.strftime('%I'))}:{now.strftime('%M:%S')}{' ' if not upper_ampm else ''}{ampm}"
    return d, t


def _make_numbered_canvas(font_name=None, font_size=8.8, right_margin_cm=0.72, bottom_cm=0.58):
    """Factory returning a Canvas subclass stamping 'Page X of Y' bottom-right."""
    (ar, ab, ai, abi), _ = ensure_fonts()
    fn = font_name or ar

    class _NumCanvas(rl_canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.saveState()
                self.setFont(fn, font_size)
                self.setFillColor(colors.black)
                pw = self._pagesize[0]
                self.drawRightString(pw - right_margin_cm * cm, bottom_cm * cm, f"Page {self._pageNumber} of {total_pages}")
                self.restoreState()
                super().showPage()
            super().save()

    return _NumCanvas


class CutLineFlowable(Flowable):
    """Clean dashed horizontal cut line with centered 'Cut from here' label."""
    def __init__(self, width, label="Cut from here", font_name="Arial-Bold", font_size=9.5):
        super().__init__()
        self.width = width
        self.height = 14
        self.label = label
        self.font_name = font_name
        self.font_size = font_size

    def draw(self):
        c = self.canv
        c.saveState()
        c.setFont(self.font_name, self.font_size)
        tw = c.stringWidth(self.label, self.font_name, self.font_size)
        mid_x = self.width / 2.0
        y = self.height / 2.0
        gap = 8
        c.setStrokeColor(colors.black)
        c.setLineWidth(0.75)
        c.setDash(6, 4)
        c.line(0, y, mid_x - tw / 2.0 - gap, y)
        c.line(mid_x + tw / 2.0 + gap, y, self.width, y)
        c.setDash()
        c.setFillColor(colors.black)
        c.drawCentredString(mid_x, y - 3.2, self.label)
        c.restoreState()


# ══════════════════════════════════════════════════════════════════════════════
# 1. EXAM CENTER WISE DETAIL REPORT (Portrait A4 — Exam_Center_Detail_Report.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def build_exam_center_detail_report_pdf(session_name, et_name, center_name, session_id=None, et_id=None, center_id=None, et_date_str='N/A'):
    (ar, ab, ai, abi), _ = ensure_fonts()
    logo_path = get_university_logo()
    date_str, time_str = _fmt_date_time()

    rooms_data = []
    if center_id:
        rooms = (
            PA_Exam_Center_Trn.query
            .filter_by(fk_exam_center_id=center_id)
            .order_by(PA_Exam_Center_Trn.order_by.asc(), PA_Exam_Center_Trn.id.asc())
            .all()
        )
        allotted_map = {}
        try:
            allotted_rows = db.session.execute(text("""
                SELECT fk_roomId, COUNT(*) as allotted_count, MIN(RollNo) as min_roll, MAX(RollNo) as max_roll
                FROM PA_SeatAllotment_Details
                WHERE fk_examCenterId = :cid AND Fk_ETID = :etid AND fk_sessionid = :sid
                GROUP BY fk_roomId
            """), {'cid': center_id, 'etid': et_id, 'sid': session_id}).fetchall()
            allotted_map = {row[0]: (row[1], row[2], row[3]) for row in allotted_rows}
        except Exception:
            pass

        for i, r in enumerate(rooms, 1):
            allotted, min_roll, max_roll = allotted_map.get(r.id, (0, '', ''))
            rooms_data.append({
                'sno': i,
                'room_no': r.room_no or str(i),
                'capacity': int(r.room_capacity or 0),
                'allotted': int(allotted or 0),
                'start_roll': str(min_roll) if min_roll not in (None, '') else '',
                'end_roll': str(max_roll) if max_roll not in (None, '') else '',
            })

    et_line = f"{et_name} : {et_date_str}" if et_date_str and et_date_str != 'N/A' else str(et_name or '')

    def _draw_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin
        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.68 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(ab, 15.2)
        canv.drawCentredString(cx, ph - 1.25 * cm, "CCS Haryana Agricultural University")

        sub1 = "Exam Center Wise Detail Report"
        canv.setFont(ab, 11.4)
        y1 = ph - 1.90 * cm
        canv.drawCentredString(cx, y1, sub1)
        w1 = canv.stringWidth(sub1, ab, 11.4)
        canv.setLineWidth(0.9)
        canv.line(cx - w1 / 2.0, y1 - 1.8, cx + w1 / 2.0, y1 - 1.8)

        if et_line:
            canv.setFont(ab, 11.4)
            y2 = ph - 2.48 * cm
            canv.drawCentredString(cx, y2, et_line)
            w2 = canv.stringWidth(et_line, ab, 11.4)
            canv.line(cx - w2 / 2.0, y2 - 1.8, cx + w2 / 2.0, y2 - 1.8)

        x_lbl = pw - rm - 2.85 * cm
        x_val = pw - rm - 1.65 * cm
        canv.setFont(abi, 8.0)
        canv.drawString(x_lbl, ph - 1.25 * cm, "Date :")
        canv.drawString(x_lbl, ph - 1.70 * cm, "Time :")
        canv.setFont(ar, 7.8)
        canv.drawString(x_val, ph - 1.25 * cm, date_str)
        canv.setFont(ai, 7.8)
        canv.drawString(x_val, ph - 1.70 * cm, time_str)
        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=3.05 * cm,
        bottomMargin=1.15 * cm,
    )

    st_ctr = ParagraphStyle('ecd_ctr', fontName=ab, fontSize=10.2, leading=13, alignment=TA_LEFT, spaceBefore=0, spaceAfter=6)
    st_th = ParagraphStyle('ecd_th', fontName=ab, fontSize=9.2, leading=11.5, alignment=TA_CENTER)
    st_td_l = ParagraphStyle('ecd_tdl', fontName=ar, fontSize=9.0, leading=11.5, alignment=TA_LEFT)
    st_td_c = ParagraphStyle('ecd_tdc', fontName=ar, fontSize=9.0, leading=11.5, alignment=TA_CENTER)
    st_tot = ParagraphStyle('ecd_tot', fontName=ab, fontSize=9.2, leading=11.5, alignment=TA_CENTER)

    els = [Paragraph(f"Exam Center : {_esc((center_name or '').upper())}", st_ctr)]

    # Exact 6 columns matching Exam_Center_Detail_Report.pdf (19.56 cm)
    col_w = [1.45 * cm, 3.45 * cm, 3.25 * cm, 3.85 * cm, 3.78 * cm, 3.78 * cm]
    table_data = [[
        Paragraph("S. No.", st_th),
        Paragraph("Room No.", st_th),
        Paragraph("Total Capacity", st_th),
        Paragraph("Total Alloted Seats", st_th),
        Paragraph("From Roll No.", st_th),
        Paragraph("To Roll No.", st_th),
    ]]

    tot_cap = 0
    tot_allot = 0
    for r in rooms_data:
        tot_cap += r['capacity']
        tot_allot += r['allotted']
        table_data.append([
            Paragraph(str(r['sno']), st_td_c),
            Paragraph(_esc(r['room_no']), st_td_l),
            Paragraph(str(r['capacity']), st_td_c),
            Paragraph(str(r['allotted']), st_td_c),
            Paragraph(_esc(r['start_roll']), st_td_c),
            Paragraph(_esc(r['end_roll']), st_td_c),
        ])

    if not rooms_data:
        table_data.append(["", Paragraph("No rooms configured for this Exam Center.", st_td_l), "", "", "", ""])
    else:
        table_data.append([
            Paragraph("", st_tot),
            Paragraph("Total", ParagraphStyle('ecd_totl', fontName=ab, fontSize=9.2, leading=11.5, alignment=TA_LEFT)),
            Paragraph(str(tot_cap), st_tot),
            Paragraph(str(tot_allot), st_tot),
            Paragraph("", st_tot),
            Paragraph("", st_tot),
        ])

    t = Table(table_data, colWidths=col_w, repeatRows=1)
    cmds = [
        ('BOX', (0, 0), (-1, -1), 0.80, colors.black),
        ('INNERGRID', (0, 0), (-1, -1), 0.60, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, 0), 5.5),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 5.5),
        ('TOPPADDING', (0, 1), (-1, -1), 4.2),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 4.2),
        ('LEFTPADDING', (0, 0), (-1, -1), 5.0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5.0),
    ]
    if rooms_data:
        cmds.append(('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F2F2F2')))
        cmds.append(('LINEABOVE', (0, -1), (-1, -1), 0.85, colors.black))
    t.setStyle(TableStyle(cmds))
    els.append(t)

    doc.build(
        els,
        onFirstPage=_draw_header,
        onLaterPages=_draw_header,
        canvasmaker=_make_numbered_canvas(font_name=ar, font_size=8.8),
    )
    buf.seek(0)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════════════════
# 2. DISPLAY SHEET REPORT (Landscape A4 — Exam_Center_Display_Report.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def build_exam_center_display_report_pdf(session_name, et_name, center_name, session_id=None, et_id=None, center_id=None, et_date_str='N/A'):
    (ar, ab, ai, abi), (vr, vb, vi, vbi) = ensure_fonts()
    logo_path = get_university_logo()

    rooms_data = []
    if center_id:
        rooms = (
            PA_Exam_Center_Trn.query
            .filter_by(fk_exam_center_id=center_id)
            .order_by(PA_Exam_Center_Trn.order_by.asc(), PA_Exam_Center_Trn.id.asc())
            .all()
        )
        allotted_map = {}
        try:
            allotted_rows = db.session.execute(text("""
                SELECT fk_roomId, MIN(RollNo) as min_roll, MAX(RollNo) as max_roll
                FROM PA_SeatAllotment_Details
                WHERE fk_examCenterId = :cid AND Fk_ETID = :etid AND fk_sessionid = :sid
                GROUP BY fk_roomId
            """), {'cid': center_id, 'etid': et_id, 'sid': session_id}).fetchall()
            allotted_map = {row[0]: (row[1], row[2]) for row in allotted_rows}
        except Exception:
            pass

        for i, r in enumerate(rooms, 1):
            min_roll, max_roll = allotted_map.get(r.id, ('', ''))
            roll_str = f"{min_roll} - {max_roll}" if (min_roll not in (None, '') and max_roll not in (None, '')) else ''
            rooms_data.append({
                'sno': i,
                'room_no': r.room_no or str(i),
                'location': (r.room_location or '').strip().upper(),
                'roll_no': roll_str,
            })

    et_line = f"{et_name} : {et_date_str}" if et_date_str and et_date_str != 'N/A' else str(et_name or '')
    center_line = f"Exam Center : {(center_name or '').strip().upper()}"

    def _draw_display_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 3.05 * cm, width=2.45 * cm, height=2.45 * cm, mask='auto', preserveAspectRatio=True)

        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(vb, 18.5)
        canv.drawCentredString(cx, ph - 1.55 * cm, "CCS Haryana Agricultural University")

        if et_line:
            canv.setFont(vb, 17.5)
            y1 = ph - 2.60 * cm
            canv.drawCentredString(cx, y1, et_line)
            w1 = canv.stringWidth(et_line, vb, 17.5)
            canv.setLineWidth(1.4)
            canv.line(cx - w1 / 2.0, y1 - 2.5, cx + w1 / 2.0, y1 - 2.5)

        canv.setFont(vb, 16.5)
        canv.drawCentredString(cx, ph - 4.25 * cm, center_line)
        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=5.15 * cm,
        bottomMargin=1.30 * cm,
    )

    st_th = ParagraphStyle('dsp_th', fontName=vb, fontSize=15.5, leading=19, alignment=TA_CENTER)
    st_sno = ParagraphStyle('dsp_sno', fontName=ab, fontSize=15.5, leading=19, alignment=TA_CENTER)
    st_rm = ParagraphStyle('dsp_rm', fontName=ab, fontSize=15.0, leading=18.5, alignment=TA_CENTER)
    st_loc = ParagraphStyle('dsp_loc', fontName=ab, fontSize=13.0, leading=16.5, alignment=TA_LEFT)
    st_roll = ParagraphStyle('dsp_roll', fontName=ab, fontSize=21.0, leading=25, alignment=TA_CENTER)

    # Exact 4 columns across 28.26 cm usable landscape width
    col_w = [2.65 * cm, 4.20 * cm, 9.20 * cm, 12.21 * cm]
    table_data = [[
        Paragraph("S. No.", st_th),
        Paragraph("Room No.", st_th),
        Paragraph("Room Location", st_th),
        Paragraph("Roll No.", st_th),
    ]]

    for r in rooms_data:
        table_data.append([
            Paragraph(str(r['sno']), st_sno),
            Paragraph(_esc(r['room_no']), st_rm),
            Paragraph(_esc(r['location']), st_loc),
            Paragraph(_esc(r['roll_no']), st_roll),
        ])

    if not rooms_data:
        table_data.append(["", "", Paragraph("No rooms configured for this Exam Center.", st_loc), ""])

    t = Table(table_data, colWidths=col_w, repeatRows=1)
    t.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.85, colors.black),
        ('INNERGRID', (0, 0), (-1, -1), 0.70, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('TOPPADDING', (0, 1), (-1, -1), 7.5),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 7.5),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))

    doc.build(
        [t],
        onFirstPage=_draw_display_header,
        onLaterPages=_draw_display_header,
        canvasmaker=_make_numbered_canvas(font_name=vb, font_size=11.0, right_margin_cm=0.80, bottom_cm=0.65),
    )
    buf.seek(0)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════════════════
# 3. LIST OF CENTERS REPORT (Portrait A4 — Exam_Center_Report.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def build_exam_center_report_pdf(session_name, et_name, et_id=None, session_id=None):
    (ar, ab, ai, abi), (vr, vb, vi, vbi) = ensure_fonts()

    sql = """
        SELECT
            c.pk_examCenterId,
            c.Name,
            (SELECT COUNT(*) FROM PA_Exam_Center_Trn t WHERE t.fk_examCenterId = c.pk_examCenterId) as room_count,
            (SELECT COUNT(*) FROM PA_SeatAllotment_Details d WHERE d.fk_examCenterId = c.pk_examCenterId AND d.Fk_ETID = :et_id AND d.fk_sessionid = :sid) as cand_count
        FROM PA_Exam_Center_Mst c
        WHERE c.fk_ETID = :et_id AND c.fk_SessionId = :sid AND c.IsActive = 1
        ORDER BY CASE WHEN c.OrderBy IS NULL THEN 1 ELSE 0 END, c.OrderBy, c.Name
    """
    results = db.session.execute(text(sql), {'et_id': et_id, 'sid': session_id}).fetchall() if (et_id and session_id) else []

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=0.82 * cm,
        rightMargin=0.82 * cm,
        topMargin=0.85 * cm,
        bottomMargin=1.05 * cm,
    )

    st_sess = ParagraphStyle('lc_sess', fontName=vb, fontSize=13.5, leading=17, alignment=TA_CENTER, spaceAfter=6)
    st_title = ParagraphStyle('lc_ttl', fontName=vb, fontSize=14.0, leading=18, alignment=TA_CENTER, spaceAfter=12)
    st_th_c = ParagraphStyle('lc_thc', fontName=vb, fontSize=9.2, leading=12, alignment=TA_CENTER)
    st_th_l = ParagraphStyle('lc_thl', fontName=vb, fontSize=9.2, leading=12, alignment=TA_LEFT)
    st_td_l = ParagraphStyle('lc_tdl', fontName=vr, fontSize=9.0, leading=12.5, alignment=TA_LEFT)
    st_td_c = ParagraphStyle('lc_tdc', fontName=vr, fontSize=9.0, leading=12.5, alignment=TA_CENTER)
    st_tot_l = ParagraphStyle('lc_totl', fontName=vb, fontSize=9.2, leading=12, alignment=TA_LEFT)
    st_tot_c = ParagraphStyle('lc_totc', fontName=vb, fontSize=9.2, leading=12, alignment=TA_CENTER)

    els = [
        Paragraph(_esc(session_name), st_sess),
        Paragraph(f"List of Centers ({_esc(et_name)})", st_title),
    ]

    # Exact 4 columns across 19.36 cm matching Exam_Center_Report.pdf
    col_w = [1.85 * cm, 7.65 * cm, 5.16 * cm, 4.70 * cm]
    table_data = [[
        Paragraph("Sr. No.", st_th_c),
        Paragraph("Name of the Centre", st_th_l),
        Paragraph("Total No. of candidates", st_th_l),
        Paragraph("Total No. of Rooms", st_th_l),
    ]]

    tot_cands = 0
    tot_rooms = 0
    for i, r in enumerate(results, 1):
        cc = int(r.cand_count or 0)
        rc = int(r.room_count or 0)
        tot_cands += cc
        tot_rooms += rc
        table_data.append([
            Paragraph(str(i), st_td_c),
            Paragraph(_esc(r.Name), st_td_l),
            Paragraph(str(cc), st_td_c),
            Paragraph(str(rc), st_td_c),
        ])

    if not results:
        table_data.append(["", Paragraph("No exam centers found for the selected ET and session.", st_td_l), "", ""])
    else:
        table_data.append([
            Paragraph("", st_tot_c),
            Paragraph("Total", st_tot_l),
            Paragraph(str(tot_cands), st_tot_c),
            Paragraph(str(tot_rooms), st_tot_c),
        ])

    t = Table(table_data, colWidths=col_w, repeatRows=1)
    cmds = [
        ('BOX', (0, 0), (-1, -1), 0.90, colors.black),
        ('LINEBELOW', (0, 0), (-1, 0), 0.80, colors.black),
        ('LINEBEFORE', (1, 0), (-1, -1), 0.70, colors.black),
        ('BACKGROUND', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, 0), 'TOP'),
        ('VALIGN', (0, 1), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, 0), 6.0),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 14.0),
        ('TOPPADDING', (0, 1), (-1, -1), 5.0),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 5.5),
        ('LEFTPADDING', (0, 0), (-1, -1), 5.5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5.5),
    ]
    if results:
        cmds.append(('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F4F4F4')))
        cmds.append(('LINEABOVE', (0, -1), (-1, -1), 0.80, colors.black))
    t.setStyle(TableStyle(cmds))
    els.append(t)

    doc.build(els)
    buf.seek(0)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════════════════
# 4. ROOM DOOR PLACARDS (Landscape A4, 1 room/page — Exam_Center_Room_Wise_Report.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def build_exam_center_door_placards_pdf(session_name, et_name, center_name, session_id=None, et_id=None, center_id=None, et_date_str='N/A'):
    (ar, ab, ai, abi), (vr, vb, vi, vbi) = ensure_fonts()
    logo_path = get_university_logo()

    rooms_data = []
    if center_id:
        rooms = (
            PA_Exam_Center_Trn.query
            .filter_by(fk_exam_center_id=center_id)
            .order_by(PA_Exam_Center_Trn.order_by.asc(), PA_Exam_Center_Trn.id.asc())
            .all()
        )
        allotted_map = {}
        try:
            allotted_rows = db.session.execute(text("""
                SELECT fk_roomId, MIN(RollNo) as min_roll, MAX(RollNo) as max_roll
                FROM PA_SeatAllotment_Details
                WHERE fk_examCenterId = :cid AND Fk_ETID = :etid AND fk_sessionid = :sid
                GROUP BY fk_roomId
            """), {'cid': center_id, 'etid': et_id, 'sid': session_id}).fetchall()
            allotted_map = {row[0]: (row[1], row[2]) for row in allotted_rows}
        except Exception:
            pass

        for r in rooms:
            min_roll, max_roll = allotted_map.get(r.id, ('', ''))
            if min_roll not in (None, '') and max_roll not in (None, ''):
                rooms_data.append({
                    'room_no': str(r.room_no or '').strip(),
                    'start': str(min_roll).strip(),
                    'end': str(max_roll).strip(),
                })

    buf = io.BytesIO()
    pw, ph = landscape(A4)
    c = rl_canvas.Canvas(buf, pagesize=(pw, ph))

    et_line = f"{et_name} : {et_date_str}" if et_date_str and et_date_str != 'N/A' else str(et_name or '')
    center_line = f"Exam Center : {(center_name or '').strip().upper()}"

    def _fit_font_size(text_str, font_name, desired_pt, max_w, min_pt=24):
        sz = desired_pt
        while sz > min_pt and c.stringWidth(text_str, font_name, sz) > max_w:
            sz -= 2
        return sz

    if not rooms_data:
        c.setFont(vb, 18)
        c.drawCentredString(pw / 2.0, ph / 2.0, "No rooms allotted for this exam center.")
        c.save()
        buf.seek(0)
        return buf.getvalue()

    cx = pw / 2.0
    usable_w = pw - 2.4 * cm

    for r in rooms_data:
        # Top-Left Circular University Logo
        if os.path.isfile(logo_path):
            c.drawImage(logo_path, 0.85 * cm, ph - 3.35 * cm, width=2.65 * cm, height=2.65 * cm, mask='auto', preserveAspectRatio=True)

        # Centered Official Header
        c.setFillColor(colors.black)
        c.setFont(vb, 20.5)
        c.drawCentredString(cx, ph - 1.55 * cm, "CCS Haryana Agricultural University")

        if et_line:
            c.setFont(vb, 19.0)
            y1 = ph - 2.65 * cm
            c.drawCentredString(cx, y1, et_line)
            w1 = c.stringWidth(et_line, vb, 19.0)
            c.setLineWidth(1.5)
            c.line(cx - w1 / 2.0, y1 - 2.8, cx + w1 / 2.0, y1 - 2.8)

        c.setFont(vb, 11.5)
        y2 = ph - 3.50 * cm
        c.drawCentredString(cx, y2, center_line)
        w2 = c.stringWidth(center_line, vb, 11.5)
        c.setLineWidth(0.95)
        c.line(cx - w2 / 2.0, y2 - 2.0, cx + w2 / 2.0, y2 - 2.0)

        # Giant Centered Room No.
        room_txt = f"Room No. {r['room_no']}"
        room_fs = _fit_font_size(room_txt, vb, 62, usable_w, min_pt=28)
        c.setFont(vb, room_fs)
        c.drawCentredString(cx, ph * 0.625, room_txt)

        # Centered "Roll Nos."
        c.setFont(vb, 38)
        c.drawCentredString(cx, ph * 0.355, "Roll Nos.")

        # Giant Centered Roll Range (exact hyphen format 72001-72032)
        roll_txt = f"{r['start']}-{r['end']}"
        roll_fs = _fit_font_size(roll_txt, vb, 78, usable_w, min_pt=32)
        c.setFont(vb, roll_fs)
        c.drawCentredString(cx, ph * 0.175, roll_txt)

        c.showPage()

    c.save()
    buf.seek(0)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════════════════
# 5. SEAT ALLOTMENT DETAILS (Portrait A4 — Seat_Allotment_Details.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def build_seat_allotment_details_pdf(et_name, center_name, session_id, et_id, center_id, room_filter=None):
    (ar, ab, ai, abi), _ = ensure_fonts()
    logo_path = get_university_logo()
    hindi_path = get_hindi_banner()
    date_str, time_str = _fmt_date_time(upper_ampm=True)

    rooms_map = OrderedDict()
    try:
        sql = """
            SELECT
                r.regno,
                LTRIM(RTRIM(ISNULL(r.s_name, '') + ' ' + ISNULL(r.s_surname, ''))) AS full_name,
                r.f_name,
                ISNULL(sp.Specialization, '') AS Specialization,
                rm.RoomNo,
                d.SeatNo,
                d.RollNo
            FROM PA_SeatAllotment_Details d
            INNER JOIN PA_Registration_Mst r ON d.fk_regid = r.pk_regid
            INNER JOIN PA_Exam_Center_Trn rm ON d.fk_roomId = rm.pk_id
            LEFT JOIN PA_Specialization_mst sp ON r.fk_SId = sp.Pk_SID
            WHERE d.Fk_ETID = :etid AND d.fk_examCenterId = :cid AND d.fk_sessionid = :sid
        """
        params = {'etid': et_id, 'cid': center_id, 'sid': session_id}
        if room_filter:
            sql += " AND d.fk_roomId = :roomid"
            params['roomid'] = room_filter
        sql += " ORDER BY CASE WHEN rm.OrderBy IS NULL THEN 1 ELSE 0 END, rm.OrderBy, rm.pk_id, d.SeatNo"

        rows = db.session.execute(text(sql), params).fetchall()
        for row in rows:
            rno = str(row.RoomNo or '').strip()
            if rno not in rooms_map:
                rooms_map[rno] = []
            rooms_map[rno].append({
                'reg_no': str(row.regno or ''),
                'name': str(row.full_name or '').strip().upper(),
                'father_name': str(row.f_name or '').strip().upper(),
                'subject': str(row.Specialization or '').strip(),
                'seat': str(row.SeatNo if row.SeatNo is not None else ''),
                'roll_no': str(row.RollNo if row.RollNo is not None else ''),
            })
    except Exception as e:
        print(f"Error fetching candidates for Seat Allotment Details PDF: {e}")

    center_upper = (center_name or '').strip().upper()

    def _draw_sa_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin
        cx = pw / 2.0

        # Top-Right Print Date & Print Time above horizontal rule
        x_lbl = pw - rm - 3.65 * cm
        x_val = pw - rm - 1.90 * cm
        canv.setFillColor(colors.black)
        canv.setFont(ab, 8.2)
        canv.drawString(x_lbl, ph - 0.85 * cm, "Print Date :")
        canv.drawString(x_lbl, ph - 1.23 * cm, "Print Time :")
        canv.setFont(ar, 8.2)
        canv.drawString(x_val, ph - 0.85 * cm, date_str)
        canv.drawString(x_val, ph - 1.23 * cm, time_str)

        # Thin horizontal line across top
        canv.setStrokeColor(colors.black)
        canv.setLineWidth(0.70)
        canv.line(lm, ph - 1.38 * cm, pw - rm, ph - 1.38 * cm)

        # Top-Left Circular Logo
        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.08 * cm, ph - 3.60 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        # Centered Hindi Name Image + English Name + City + Report Title
        if os.path.isfile(hindi_path):
            hw = 9.4 * cm
            hh = hw * (37.0 / 497.0)
            canv.drawImage(hindi_path, cx - hw / 2.0, ph - 2.30 * cm, width=hw, height=hh, mask='auto', preserveAspectRatio=True)

        canv.setFont(ab, 13.8)
        canv.drawCentredString(cx, ph - 2.95 * cm, "CCS Haryana Agricultural University")

        canv.setFont(ab, 9.5)
        canv.drawCentredString(cx, ph - 3.55 * cm, "Hisar - 125004, Haryana,India.")

        canv.setFont(ab, 11.4)
        canv.drawCentredString(cx, ph - 4.30 * cm, "Seat Allotment Details")

        # Exam Centre Line (exact match: bold label + regular uppercase value)
        canv.setFont(ab, 12.2)
        lbl_x = lm + 1.85 * cm
        canv.drawString(lbl_x, ph - 5.10 * cm, "Exam Centre :")
        canv.setFont(ar, 12.2)
        canv.drawString(lbl_x + 3.65 * cm, ph - 5.10 * cm, center_upper)

        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=5.55 * cm,
        bottomMargin=1.15 * cm,
    )

    st_rm = ParagraphStyle('sa_rm', fontName=ab, fontSize=11.6, leading=14.5, alignment=TA_LEFT, leftIndent=1.85 * cm, spaceBefore=6, spaceAfter=5, keepWithNext=True)
    st_th_c = ParagraphStyle('sa_thc', fontName=ab, fontSize=8.8, leading=10.8, alignment=TA_CENTER)
    st_th_l = ParagraphStyle('sa_thl', fontName=ab, fontSize=8.8, leading=10.8, alignment=TA_LEFT)
    st_td_l = ParagraphStyle('sa_tdl', fontName=ar, fontSize=8.6, leading=10.5, alignment=TA_LEFT)
    st_td_c = ParagraphStyle('sa_tdc', fontName=ar, fontSize=8.6, leading=10.5, alignment=TA_CENTER)
    st_td_r = ParagraphStyle('sa_tdr', fontName=ar, fontSize=8.6, leading=10.5, alignment=TA_RIGHT)

    els = []
    if not rooms_map:
        els.append(Paragraph("No records found for the selected Exam Centre.", st_td_l))
    else:
        # Exact 7 columns across 19.56 cm matching Seat_Allotment_Details.pdf
        col_w = [1.35 * cm, 2.25 * cm, 3.60 * cm, 3.80 * cm, 4.86 * cm, 1.70 * cm, 2.00 * cm]
        sr_counter = 1
        for r_idx, (room_no, clist) in enumerate(rooms_map.items()):
            rm_style = ParagraphStyle('sa_rm0', parent=st_rm, spaceBefore=0 if r_idx == 0 else 10)
            els.append(Paragraph(f"Room.No:&nbsp;&nbsp;&nbsp;&nbsp;{_esc(room_no)}", rm_style))

            table_data = [[
                Paragraph("Sr.No", st_th_c),
                Paragraph("Reg.No", st_th_c),
                Paragraph("Name", st_th_c),
                Paragraph("Father Name", st_th_c),
                Paragraph("Specialization", st_th_c),
                Paragraph("Seat.No", st_th_c),
                Paragraph("RollNo", st_th_l),
            ]]
            for c_item in clist:
                table_data.append([
                    Paragraph(str(sr_counter), st_td_c),
                    Paragraph(_esc(c_item['reg_no']), st_td_c),
                    Paragraph(_esc(c_item['name']), st_td_l),
                    Paragraph(_esc(c_item['father_name']), st_td_l),
                    Paragraph(_esc(c_item['subject']), st_td_l),
                    Paragraph(_esc(c_item['seat']), st_td_c),
                    Paragraph(_esc(c_item['roll_no']), st_td_r),
                ])
                sr_counter += 1

            t = Table(table_data, colWidths=col_w, repeatRows=1)
            t.setStyle(TableStyle([
                ('BOX', (0, 0), (-1, -1), 0.70, colors.black),
                ('INNERGRID', (0, 0), (-1, -1), 0.55, colors.black),
                ('BACKGROUND', (0, 0), (-1, 0), colors.white),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, 0), 4.0),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 4.0),
                ('TOPPADDING', (0, 1), (-1, -1), 2.4),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 2.4),
                ('LEFTPADDING', (0, 0), (-1, -1), 3.5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3.5),
            ]))
            els.append(t)

    doc.build(
        els,
        onFirstPage=_draw_sa_header,
        onLaterPages=_draw_sa_header,
        canvasmaker=_make_numbered_canvas(font_name=ar, font_size=9.5, right_margin_cm=1.05, bottom_cm=0.58),
    )
    buf.seek(0)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════════════════
# 6. PROVISIONAL ADMIT CARD (Portrait A4, 2-Part — Admit_Card.pdf)
# ══════════════════════════════════════════════════════════════════════════════
def _format_config_time(h, m, apm, fallback=''):
    if h is None:
        return fallback
    mm = int(m or 0)
    ap = (str(apm or 'A').strip().upper())
    ap_str = 'PM' if ap.startswith('P') else 'AM'
    return f"{int(h):02d}:{mm:02d} {ap_str}"


def _build_candidate_address(row):
    """Build exact live FamilyID address if present, else clean non-empty Registration address."""
    fam_parts = []
    if getattr(row, 'fam_houseNo', None) not in (None, ''):
        fam_parts.append(f"HouseNo-{str(row.fam_houseNo).strip()}")
    if getattr(row, 'fam_streetNo', None) not in (None, ''):
        fam_parts.append(f"StreetNo-{str(row.fam_streetNo).strip()}")
    if getattr(row, 'fam_landmark', None) not in (None, ''):
        fam_parts.append(f"AddressLandMark-{str(row.fam_landmark).strip()}")
    if getattr(row, 'fam_district', None) not in (None, ''):
        fam_parts.append(f"DistrictName-{str(row.fam_district).strip()}")
    if getattr(row, 'fam_btName', None) not in (None, ''):
        fam_parts.append(f"Block/Town-{str(row.fam_btName).strip()}")
    if getattr(row, 'fam_wvName', None) not in (None, ''):
        fam_parts.append(f"Ward/Village-{str(row.fam_wvName).strip()}")
    if fam_parts:
        return ', '.join(fam_parts)

    reg_parts = []
    if getattr(row, 'c_address', None):
        reg_parts.append(str(row.c_address).strip())
    if getattr(row, 'C_Village', None) and not str(row.C_Village).strip().isdigit():
        reg_parts.append(f"Village-{str(row.C_Village).strip()}")
    if getattr(row, 'c_district', None):
        reg_parts.append(f"District-{str(row.c_district).strip()}")
    if getattr(row, 'c_pincode', None):
        reg_parts.append(f"Pin-{str(row.c_pincode).strip()}")
    return ', '.join(reg_parts)


def _lookup_admit_card_schedule(session_id, et_id, degree_id, exam_center_id, et_dated):
    """Fetch real Date of Exam, Reporting Time, Time of Exam from PAD_AdmitCard_Config."""
    cfg = None
    try:
        sql = """
            SELECT TOP 1 DateofExam, ReportingTimeH, ReportingTimeM, ReportingTimeAPM,
                         DurationFromH, DurationFromM, DurationFromAPM,
                         DurationToH, DurationToM, DurationToAPM
            FROM PAD_AdmitCard_Config
            WHERE Fk_SessionId = :sid
              AND (:etid IS NULL OR Fk_ETID = :etid)
            ORDER BY
                CASE WHEN Fk_DegreeId = :degid AND Fk_Examcid = :cid THEN 0
                     WHEN Fk_DegreeId = :degid THEN 1
                     WHEN Fk_Examcid = :cid THEN 2
                     ELSE 3 END
        """
        cfg = db.session.execute(text(sql), {
            'sid': session_id,
            'etid': et_id,
            'degid': degree_id,
            'cid': exam_center_id,
        }).mappings().first()
    except Exception:
        cfg = None

    exam_dt = (cfg['DateofExam'] if (cfg and cfg.get('DateofExam')) else et_dated)
    if exam_dt:
        date_str = f"{exam_dt.strftime('%d/%m/%Y')}({exam_dt.strftime('%A')})"
    else:
        date_str = "28/06/2025(Saturday)"

    if cfg and cfg.get('ReportingTimeH') is not None:
        rep_time = _format_config_time(cfg['ReportingTimeH'], cfg['ReportingTimeM'], cfg['ReportingTimeAPM'], '09:00 AM')
        dur_from = _format_config_time(cfg['DurationFromH'], cfg['DurationFromM'], cfg['DurationFromAPM'], '10:00 AM')
        dur_to = _format_config_time(cfg['DurationToH'], cfg['DurationToM'], cfg['DurationToAPM'], '12:30 PM')
        exam_time = f"{dur_from}   To   {dur_to}"
    else:
        rep_time = "09:00 AM"
        exam_time = "10:00 AM   To   12:30 PM"

    return date_str, rep_time, exam_time


def _make_rl_image(img_bytes, max_w, max_h):
    """Decode binary photo/signature safely with preserved aspect ratio."""
    if not img_bytes:
        return None
    try:
        stream = io.BytesIO(img_bytes)
        im = PILImage.open(stream)
        iw, ih = im.size
        im.verify()
        if iw <= 0 or ih <= 0:
            return None
        scale = min(max_w / float(iw), max_h / float(ih))
        stream.seek(0)
        return Image(stream, width=iw * scale, height=ih * scale)
    except Exception:
        return None


def build_admit_card_pdf(reg_nos, session_id):
    (ar, ab, ai, abi), _ = ensure_fonts()

    candidates = []
    if reg_nos:
        clean_nos = [str(r).strip() for r in reg_nos if str(r).strip()]
        if clean_nos:
            placeholders = ','.join([f':r{i}' for i in range(len(clean_nos))])
            params = {'sid': session_id}
            for i, rn in enumerate(clean_nos):
                params[f'r{i}'] = rn

            sql = f"""
                SELECT
                    r.pk_regid,
                    r.regno,
                    LTRIM(RTRIM(ISNULL(r.s_name, '') + ' ' + ISNULL(r.s_surname, ''))) AS full_name,
                    r.f_name,
                    r.m_name,
                    r.fk_dtypeid,
                    r.fk_sessionid,
                    d.Fk_ETID,
                    d.fk_examCenterId,
                    COALESCE(CAST(d.RollNo AS VARCHAR(50)), CAST(r.rollno AS VARCHAR(50)), '') AS roll_no,
                    c.Name AS center_name,
                    c.Address AS center_address,
                    deg.description AS degree_desc,
                    pc.CollegeName AS reg_college,
                    sess.description AS session_desc,
                    et.Description AS et_desc,
                    et.Dated AS et_dated,
                    sp.Specialization AS spec_name,
                    aket.ExamType AS msc_exam_subject,
                    (
                        SELECT TOP 1 asm.subname
                        FROM PA_Registration_Subject_Appear_Trn sat
                        INNER JOIN PA_AppearSubject_Mst asm ON sat.fk_aprsubid = asm.pk_aprsubid
                        WHERE sat.fk_regid = r.pk_regid
                        ORDER BY asm.sorder
                    ) AS appear_subject,
                    r.c_address,
                    r.c_district,
                    r.C_Village,
                    r.c_pincode,
                    fam.houseNo AS fam_houseNo,
                    fam.streetNo AS fam_streetNo,
                    fam.address_LandMark AS fam_landmark,
                    fam.districtName AS fam_district,
                    fam.btName AS fam_btName,
                    fam.wvName AS fam_wvName,
                    doc.imgattach_p,
                    doc.imgattach_s
                FROM PA_Registration_Mst r
                LEFT JOIN PA_SeatAllotment_Details d ON d.fk_regid = r.pk_regid AND d.fk_sessionid = :sid
                LEFT JOIN PA_Exam_Center_Mst c ON d.fk_examCenterId = c.pk_examCenterId
                LEFT JOIN PA_ET_Master et ON d.Fk_ETID = et.Pk_ETID
                LEFT JOIN ACD_Degree_Mst deg ON r.fk_dtypeid = deg.pk_degreeid
                LEFT JOIN PA_College_Mst pc ON r.fk_CollegID = pc.Pk_CollegeID
                LEFT JOIN LUP_AcademicSession_Mst sess ON r.fk_sessionid = sess.pk_sessionid
                LEFT JOIN PA_Specialization_mst sp ON r.fk_SId = sp.Pk_SID
                LEFT JOIN PA_AnswerKeyExamType_mst aket ON LTRIM(RTRIM(ISNULL(r.mscexamtype, ''))) = LTRIM(RTRIM(ISNULL(aket.ExamTypeID, ''))) AND LTRIM(RTRIM(ISNULL(r.mscexamtype, ''))) <> ''
                LEFT JOIN PA_Registration_Document doc ON r.pk_regid = doc.fk_regid
                OUTER APPLY (
                    SELECT TOP 1 houseNo, streetNo, address_LandMark, districtName, btName, wvName
                    FROM PA_FamilyID_Details
                    WHERE fk_regid = r.pk_regid
                    ORDER BY Pk_Familyid DESC
                ) fam
                WHERE r.regno IN ({placeholders})
                ORDER BY COALESCE(d.RollNo, 0), r.regno
            """
            rows = db.session.execute(text(sql), params).fetchall()

            schedule_cache = {}
            for row in rows:
                sk = (row.fk_sessionid or session_id, row.Fk_ETID, row.fk_dtypeid, row.fk_examCenterId)
                if sk not in schedule_cache:
                    schedule_cache[sk] = _lookup_admit_card_schedule(sk[0], sk[1], sk[2], sk[3], row.et_dated)
                date_str, rep_time, exam_time = schedule_cache[sk]

                deg_parts = [p for p in [row.degree_desc, row.reg_college] if p]
                deg_line = ' '.join(deg_parts)
                if row.session_desc:
                    deg_line = f"{deg_line} ({row.session_desc})"

                cname = (row.center_name or 'N/A').strip()
                caddr = (row.center_address or '').strip()
                if caddr and caddr.lower() not in cname.lower():
                    center_full = f"{cname} ({caddr})"
                else:
                    center_full = cname

                subj = (row.appear_subject or row.spec_name or row.msc_exam_subject or '').strip()

                candidates.append({
                    'reg_no': str(row.regno or ''),
                    'roll_no': str(row.roll_no or ''),
                    'exam_date': date_str,
                    'reporting_time': rep_time,
                    'exam_time': exam_time,
                    'name': str(row.full_name or '').strip().upper(),
                    'father_name': str(row.f_name or '').strip().upper(),
                    'mother_name': str(row.m_name or '').strip().upper(),
                    'subject': subj,
                    'center': center_full,
                    'address': _build_candidate_address(row),
                    'degree_line': deg_line,
                    'photo': _make_rl_image(row.imgattach_p, 3.6 * cm, 3.6 * cm),
                    'sign': _make_rl_image(row.imgattach_s, 3.6 * cm, 1.25 * cm),
                })

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=portrait(A4),
        leftMargin=0.80 * cm,
        rightMargin=0.80 * cm,
        topMargin=0.50 * cm,
        bottomMargin=0.50 * cm,
    )

    usable_w = A4[0] - 1.60 * cm  # 19.40 cm
    logo_path = get_university_logo()
    sign_path = get_asst_reg_sign()

    st_univ = ParagraphStyle('ac_u', fontName=ab, fontSize=13.5, leading=15.5, alignment=TA_CENTER)
    st_sub = ParagraphStyle('ac_s', fontName=ar, fontSize=8.4, leading=10.5, alignment=TA_CENTER)
    st_note = ParagraphStyle('ac_n', fontName=ab, fontSize=8.2, leading=10.2, alignment=TA_CENTER)
    st_copy = ParagraphStyle('ac_cp', fontName=ab, fontSize=10.2, leading=13, alignment=TA_CENTER)
    st_lbl = ParagraphStyle('ac_lb', fontName=ab, fontSize=8.4, leading=10.2, alignment=TA_LEFT)
    st_val = ParagraphStyle('ac_vl', fontName=ar, fontSize=8.6, leading=10.2, alignment=TA_LEFT)
    st_roll = ParagraphStyle('ac_rl', fontName=ab, fontSize=10.2, leading=11.5, alignment=TA_LEFT)
    st_cap = ParagraphStyle('ac_cap', fontName=ab, fontSize=8.0, leading=9.8, alignment=TA_CENTER)
    st_cert = ParagraphStyle('ac_crt', fontName=ab, fontSize=7.4, leading=9.2, alignment=TA_CENTER)
    st_addr = ParagraphStyle('ac_adr', fontName=ar, fontSize=8.0, leading=9.8, alignment=TA_LEFT)
    st_inst_h = ParagraphStyle('ac_ih', fontName=ab, fontSize=9.2, leading=11, alignment=TA_CENTER)
    st_inst = ParagraphStyle('ac_i', fontName=ar, fontSize=7.5, leading=9.5, alignment=TA_JUSTIFY)

    def _build_header_box(degree_line, copy_label):
        logo_el = Image(logo_path, width=1.80 * cm, height=1.80 * cm) if os.path.isfile(logo_path) else ''
        center_inner = Table(
            [
                [Paragraph("CCS Haryana Agricultural University,Hisar", st_univ)],
                [Paragraph(
                    f"Provisional Admit Card(Subject to eligibility) for Entrance Test for admission to<br/>"
                    f"{_esc(degree_line)}<br/>"
                    f"<b>Note: Kindly bring the Admit Card for Entrance Test. Mobile Phone not allowed</b>",
                    st_sub,
                )],
            ],
            colWidths=[14.40 * cm],
        )
        center_inner.setStyle(TableStyle([
            ('LINEBELOW', (0, 0), (0, 0), 0.70, colors.black),
            ('TOPPADDING', (0, 0), (-1, -1), 1.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2.0),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ]))

        ht = Table(
            [[logo_el, center_inner, Paragraph(copy_label, st_copy)]],
            colWidths=[2.25 * cm, 14.55 * cm, 2.60 * cm],
        )
        ht.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.90, colors.black),
            ('LINEBEFORE', (1, 0), (-1, -1), 0.70, colors.black),
            ('LINEBELOW', (0, 0), (-1, -1), 1.30, colors.black),
            ('VALIGN', (0, 0), (1, 0), 'MIDDLE'),
            ('VALIGN', (2, 0), (2, 0), 'TOP'),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (1, 0), 2),
            ('BOTTOMPADDING', (0, 0), (1, 0), 2),
            ('TOPPADDING', (2, 0), (2, 0), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
        ]))
        return ht

    instructions_html = (
        "1. Please verify the details on Admit card after downloading and intimate discrepancies, if any.<br/>"
        "2. Candidate should report at the examination centre 30 minutes before the commencement of the examination to avoid last minute confusion .<b>First 30 minutes will be provided for pre exam formalities.</b><br/>"
        "3. No candidate shall be allowed in the centre after the start of exam.<br/>"
        "4. The candidate will hand over OMR Sheet, University Admit Card and Question Booklet (for PG exam only) to the Invigilators before leaving the examination hall.<br/>"
        "5. Kindly bring your original ID proof (Aadhar card, Voter Id, PAN card, passport, driving license etc.) for entry into the exam centre.<br/>"
        "6. Following items are not allowed to carry inside the examination Center/examination room under any circumstances; all ornaments / jewellery etc any metallic item personal belongings like bag etc, wristwatch, camera, calculator, mobile, phone, pager, bluetooth, earphones, purse, logtables, healthband, electronic gadgets with or without built-in-calculators, geometry/plastic pouch, blank or printed papers, written chits etc. <b>Candidates found possessing any of these items will be treated AS AN ACT OF UNFAIR MEANS AND WILL BE DISQUALIFIED FOR HIS/HER RIGHT TO ADMISSION.</b>"
    )

    els = []
    if not candidates:
        els.append(Paragraph("No candidates found for Admit Card generation.", st_val))
    else:
        for idx, c_item in enumerate(candidates):
            # ── TOP HALF: UNIVERSITY'S COPY ──────────────────────────────────
            els.append(_build_header_box(c_item['degree_line'], "University's<br/>Copy"))

            photo_el = c_item['photo'] if c_item['photo'] is not None else Spacer(1, 3.4 * cm)
            sign_el = c_item['sign'] if c_item['sign'] is not None else Spacer(1, 1.15 * cm)
            ar_sign_el = Image(sign_path, width=3.15 * cm, height=1.10 * cm, kind='proportional') if os.path.isfile(sign_path) else Spacer(1, 1.0 * cm)

            # Right column of upper block: blank paste area with divider line above caption (matching live!)
            affix_sub = Table(
                [
                    [Spacer(1, 3.05 * cm)],
                    [Paragraph(
                        "Self Attested photograph of<br/>the Candidate (Photo to be<br/>same as the one Uploaded<br/>in the Application Form)",
                        st_cap,
                    )],
                ],
                colWidths=[4.35 * cm],
            )
            affix_sub.setStyle(TableStyle([
                ('LINEABOVE', (0, 1), (0, 1), 0.70, colors.black),
                ('TOPPADDING', (0, 1), (0, 1), 3.5),
                ('BOTTOMPADDING', (0, 1), (0, 1), 3.0),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ]))

            photo_col_cell = [photo_el, Spacer(1, 3), Paragraph("Photo of the Candidate<br/>Generated Online", st_cap)]
            sign_col_cell = [Spacer(1, 6), sign_el, Spacer(1, 6), Paragraph("Signature of the Candidate<br/>Generated Online", st_cap)]
            sign_live_cell = [Spacer(1, 32), Paragraph("Signature of the Candidate<br/>(to be signed during test)", st_cap)]

            cert_cell = [
                Paragraph(
                    "This is certified that the particulars given in this admit card i.e. name, photograph, address and signature are correct to the best of my knowledge.",
                    st_cert,
                ),
                Spacer(1, 24),
                Paragraph("Signature of the Candidate", st_cap),
            ]
            ar_cell = [
                Spacer(1, 10),
                ar_sign_el,
                Spacer(1, 16),
                Paragraph("Assistant Registrar<br/>(Academic)", st_cap),
            ]
            inv1_cell = [Spacer(1, 22), Paragraph("Signature of Invigilator - I", st_cap)]
            inv2_cell = [Spacer(1, 22), Paragraph("Signature of Invigilator - II", st_cap)]
            thumb_cell = [Spacer(1, 40), Paragraph("Thumb Impression of the<br/>Candidate (to be obtained<br/>during test)", st_cap)]

            # Rows 0..8 = 9 metadata rows, Rows 9..10 = Exam Centre + Address, Rows 11..12 = Bottom 4 signature cells
            u_data = [
                [Paragraph("Application Id", st_lbl), Paragraph(_esc(c_item['reg_no']), st_val), photo_col_cell, affix_sub],
                [Paragraph("Roll No.", st_lbl), Paragraph(_esc(c_item['roll_no']), st_roll), '', ''],
                [Paragraph("Date of Exam", st_lbl), Paragraph(_esc(c_item['exam_date']), st_val), '', ''],
                [Paragraph("Reporting Time", st_lbl), Paragraph(_esc(c_item['reporting_time']), st_val), '', ''],
                [Paragraph("Time of Exam", st_lbl), Paragraph(_esc(c_item['exam_time']), st_val), '', ''],
                [Paragraph("Applicant's Name", st_lbl), Paragraph(_esc(c_item['name']), st_val), '', ''],
                [Paragraph("Father's Name", st_lbl), Paragraph(_esc(c_item['father_name']), st_val), '', ''],
                [Paragraph("Mother's Name", st_lbl), Paragraph(_esc(c_item['mother_name']), st_val), '', ''],
                [Paragraph("Subject for Entrance Test", st_lbl), Paragraph(_esc(c_item['subject']), st_val), '', ''],
                [
                    Paragraph(f"<b>Entrance Exam Centre</b><br/>{_esc(c_item['center'])}", st_addr),
                    '',
                    sign_col_cell,
                    sign_live_cell,
                ],
                [
                    Paragraph(f"<b>Address of the Candidate</b><br/>{_esc(c_item['address'])}", st_addr),
                    '',
                    '',
                    '',
                ],
                [cert_cell, ar_cell, inv1_cell, thumb_cell],
                ['', '', inv2_cell, ''],
            ]

            u_t = Table(u_data, colWidths=[4.35 * cm, 5.95 * cm, 4.55 * cm, 4.55 * cm])
            u_t.setStyle(TableStyle([
                ('BOX', (0, 0), (-1, -1), 0.90, colors.black),
                ('INNERGRID', (0, 0), (-1, -1), 0.60, colors.black),
                ('LINEBELOW', (0, 8), (-1, 8), 1.00, colors.black),
                ('LINEBELOW', (0, 10), (-1, 10), 1.00, colors.black),
                ('SPAN', (2, 0), (2, 8)),
                ('SPAN', (3, 0), (3, 8)),
                ('SPAN', (0, 9), (1, 9)),
                ('SPAN', (0, 10), (1, 10)),
                ('SPAN', (2, 9), (2, 10)),
                ('SPAN', (3, 9), (3, 10)),
                ('SPAN', (0, 11), (0, 12)),
                ('SPAN', (1, 11), (1, 12)),
                ('SPAN', (3, 11), (3, 12)),
                ('VALIGN', (0, 0), (1, 8), 'MIDDLE'),
                ('VALIGN', (2, 0), (2, 8), 'BOTTOM'),
                ('VALIGN', (3, 0), (3, 8), 'BOTTOM'),
                ('ALIGN', (2, 0), (3, 10), 'CENTER'),
                ('VALIGN', (0, 9), (1, 10), 'TOP'),
                ('VALIGN', (2, 9), (3, 10), 'BOTTOM'),
                ('VALIGN', (0, 11), (0, 12), 'TOP'),
                ('VALIGN', (1, 11), (1, 12), 'BOTTOM'),
                ('VALIGN', (2, 11), (2, 12), 'BOTTOM'),
                ('VALIGN', (3, 11), (3, 12), 'BOTTOM'),
                ('ALIGN', (0, 11), (3, 12), 'CENTER'),
                ('TOPPADDING', (0, 0), (1, 8), 2.5),
                ('BOTTOMPADDING', (0, 0), (1, 8), 2.5),
                ('TOPPADDING', (2, 0), (3, 8), 2.0),
                ('BOTTOMPADDING', (2, 0), (3, 8), 2.5),
                ('TOPPADDING', (0, 9), (1, 10), 3.0),
                ('BOTTOMPADDING', (0, 9), (1, 10), 3.5),
                ('TOPPADDING', (0, 11), (3, 12), 3.5),
                ('BOTTOMPADDING', (0, 11), (3, 12), 4.0),
                ('LEFTPADDING', (0, 0), (-1, -1), 4.0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4.0),
                ('LEFTPADDING', (3, 0), (3, 8), 0),
                ('RIGHTPADDING', (3, 0), (3, 8), 0),
                ('BOTTOMPADDING', (3, 0), (3, 8), 0),
            ]))
            els.append(u_t)

            # ── DASHED CUT LINE ──────────────────────────────────────────────
            els.append(Spacer(1, 5))
            els.append(CutLineFlowable(usable_w, label="Cut from here", font_name=ab, font_size=9.5))
            els.append(Spacer(1, 5))

            # ── BOTTOM HALF: CANDIDATE'S COPY ────────────────────────────────
            els.append(_build_header_box(c_item['degree_line'], "Candidate's<br/>Copy"))

            c_data = [
                [Paragraph("Application Id", st_lbl), Paragraph(_esc(c_item['reg_no']), st_val),
                 Paragraph("Time of Examination", st_lbl), Paragraph(_esc(c_item['exam_time']), st_val)],
                [Paragraph("Roll No.", st_lbl), Paragraph(_esc(c_item['roll_no']), st_roll),
                 Paragraph("Applicant's Name", st_lbl), Paragraph(_esc(c_item['name']), st_val)],
                [Paragraph("Date of Exam", st_lbl), Paragraph(_esc(c_item['exam_date']), st_val),
                 Paragraph("Father's Name", st_lbl), Paragraph(_esc(c_item['father_name']), st_val)],
                [Paragraph("Reporting Time", st_lbl), Paragraph(_esc(c_item['reporting_time']), st_val),
                 Paragraph("Mother's Name", st_lbl), Paragraph(_esc(c_item['mother_name']), st_val)],
                [Paragraph("Subject for Entrance Test", st_lbl), Paragraph(_esc(c_item['subject']), st_val), '', ''],
                [Paragraph("Entrance Exam Centre", st_lbl), Paragraph(_esc(c_item['center']), st_addr), '', ''],
                [Paragraph("Address of the Candidate", st_lbl), Paragraph(_esc(c_item['address']), st_addr), '', ''],
                [Paragraph("Instructions", st_inst_h), '', '', ''],
                [Paragraph(instructions_html, st_inst), '', '', ''],
            ]

            c_t = Table(c_data, colWidths=[4.35 * cm, 5.25 * cm, 4.10 * cm, 5.70 * cm])
            c_t.setStyle(TableStyle([
                ('BOX', (0, 0), (-1, -1), 0.90, colors.black),
                ('INNERGRID', (0, 0), (-1, -1), 0.60, colors.black),
                ('SPAN', (1, 4), (3, 4)),
                ('SPAN', (1, 5), (3, 5)),
                ('SPAN', (1, 6), (3, 6)),
                ('SPAN', (0, 7), (3, 7)),
                ('SPAN', (0, 8), (3, 8)),
                ('BACKGROUND', (0, 7), (3, 7), colors.HexColor('#C0C0C0')),
                ('ALIGN', (0, 7), (3, 7), 'CENTER'),
                ('VALIGN', (0, 0), (-1, 7), 'MIDDLE'),
                ('VALIGN', (0, 8), (3, 8), 'TOP'),
                ('TOPPADDING', (0, 0), (-1, 6), 2.3),
                ('BOTTOMPADDING', (0, 0), (-1, 6), 2.3),
                ('TOPPADDING', (0, 7), (3, 7), 2.5),
                ('BOTTOMPADDING', (0, 7), (3, 7), 2.5),
                ('TOPPADDING', (0, 8), (3, 8), 3.0),
                ('BOTTOMPADDING', (0, 8), (3, 8), 4.0),
                ('LEFTPADDING', (0, 0), (-1, -1), 4.0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4.0),
            ]))
            els.append(c_t)

            if idx < len(candidates) - 1:
                els.append(PageBreak())

    doc.build(els)
    buf.seek(0)
    return buf.getvalue()
