from flask import Blueprint, request, send_file, flash, redirect, url_for, render_template, session
from app import db
from app.models import PA_ET_Master, AcademicSession, PA_StaffDuties_Trn, PA_StaffDuties_Mst, PA_Exam_Center_Mst, PA_Exam_Center_Trn, StaffCategory_Mst
from app.security import safe_download_filename, sanitize_excel_cell
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape
import io
import os
import re
import collections
import openpyxl
from openpyxl.styles import Font, PatternFill, Border, Side, Alignment

# Import ReportLab modules
from reportlab.lib.pagesizes import A4, portrait
from reportlab.lib import colors
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm, mm, inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from sqlalchemy.orm import joinedload

_ARIAL_READY = False
_ARIAL_REG = 'Helvetica'
_ARIAL_BOLD = 'Helvetica-Bold'
_ARIAL_ITAL = 'Helvetica-Oblique'
_ARIAL_BI = 'Helvetica-BoldOblique'


def _ensure_arial_fonts():
    """Register Windows TrueType Arial family for exact live Crystal Reports PDF fidelity."""
    global _ARIAL_READY, _ARIAL_REG, _ARIAL_BOLD, _ARIAL_ITAL, _ARIAL_BI
    if _ARIAL_READY:
        return _ARIAL_REG, _ARIAL_BOLD, _ARIAL_ITAL, _ARIAL_BI
    _ARIAL_READY = True
    fdir = r'C:\Windows\Fonts'
    r_p = os.path.join(fdir, 'arial.ttf')
    b_p = os.path.join(fdir, 'arialbd.ttf')
    i_p = os.path.join(fdir, 'ariali.ttf')
    bi_p = os.path.join(fdir, 'arialbi.ttf')
    if os.path.isfile(r_p) and os.path.isfile(b_p):
        try:
            pdfmetrics.registerFont(TTFont('Arial', r_p))
            pdfmetrics.registerFont(TTFont('Arial-Bold', b_p))
            if os.path.isfile(i_p):
                pdfmetrics.registerFont(TTFont('Arial-Italic', i_p))
            if os.path.isfile(bi_p):
                pdfmetrics.registerFont(TTFont('Arial-BoldItalic', bi_p))
            registerFontFamily(
                'Arial',
                normal='Arial',
                bold='Arial-Bold',
                italic='Arial-Italic' if os.path.isfile(i_p) else 'Arial',
                boldItalic='Arial-BoldItalic' if os.path.isfile(bi_p) else 'Arial-Bold',
            )
            _ARIAL_REG = 'Arial'
            _ARIAL_BOLD = 'Arial-Bold'
            _ARIAL_ITAL = 'Arial-Italic' if os.path.isfile(i_p) else 'Arial'
            _ARIAL_BI = 'Arial-BoldItalic' if os.path.isfile(bi_p) else 'Arial-Bold'
        except Exception:
            pass
    return _ARIAL_REG, _ARIAL_BOLD, _ARIAL_ITAL, _ARIAL_BI


def _esc(val, default=''):
    if val is None:
        return xml_escape(str(default))
    s = str(val).strip()
    return xml_escape(s if s else str(default))


class NumberedPageCanvas(rl_canvas.Canvas):
    """Canvas subclass that stamps exact 'Page X of Y' bottom-right on every page."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        _, _, _, f_bi = _ensure_arial_fonts()
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.saveState()
            self.setFont(f_bi, 7.8)
            self.setFillColor(colors.black)
            pw = self._pagesize[0]
            self.drawRightString(pw - 0.75 * cm, 0.58 * cm, f"Page {self._pageNumber} of {total_pages}")
            self.restoreState()
            super().showPage()
        super().save()

invigilator_reports_bp = Blueprint('invigilator_reports', __name__, url_prefix='/invigilator-reports')


@invigilator_reports_bp.before_request
def check_admin_auth():
    if not session.get('user_id'):
        flash('Please login to access Invigilator Reports.', 'error')
        return redirect(url_for('main.login'))
    return None

def get_logo_path():
    from flask import current_app
    return os.path.join(current_app.root_path, 'static', 'images', 'university_logo.png')

class HeaderFooterDocTemplate(SimpleDocTemplate):
    def __init__(self, filename, title_text="", sub_title_text="", right_text1="", right_text2="", left_text="", left_sub_text="", **kw):
        super().__init__(filename, **kw)
        self.title_text = title_text
        self.sub_title_text = sub_title_text
        self.right_text1 = right_text1
        self.right_text2 = right_text2
        self.left_text = left_text
        self.left_sub_text = left_sub_text
        self.logo_path = get_logo_path()

    def beforePage(self):
        # Draw header
        self.canv.saveState()
        
        # We need a 3-column header logic.
        styles = getSampleStyleSheet()
        
        # Center title (University name)
        title_style = ParagraphStyle(
            'HeaderTitle',
            parent=styles['Normal'],
            fontName='Helvetica-Bold', # Replace with actual fonts if embedded, but Helvetica-Bold is standard
            fontSize=14.8,
            alignment=1, # Center
        )
        sub_title_style = ParagraphStyle(
            'HeaderSubTitle',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10.5,
            alignment=1,
            spaceBefore=5
        )
        
        # Left title
        left_style = ParagraphStyle(
            'HeaderLeft',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10.5,
            alignment=0, # Left
        )
        left_sub_style = ParagraphStyle(
            'HeaderLeftSub',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10.5,
            alignment=0,
            spaceBefore=3
        )
        
        # Right text (Time/Date)
        right_style = ParagraphStyle(
            'HeaderRight',
            parent=styles['Normal'],
            fontName='Helvetica-Oblique',
            fontSize=7.9,
            alignment=2, # Right
        )
        
        left_p = []
        if self.left_text:
            left_p.append(Paragraph(self.left_text, left_style))
        if self.left_sub_text:
            left_p.append(Paragraph(self.left_sub_text, left_sub_style))
            
        logo_p = []
        if os.path.exists(self.logo_path):
            logo_img = Image(self.logo_path, width=60, height=60)
            logo_p.append(logo_img)
            
        center_p = []
        if self.title_text:
            center_p.append(Paragraph(self.title_text, title_style))
        if self.sub_title_text:
            center_p.append(Paragraph(self.sub_title_text, sub_title_style))
            
        right_p = []
        if self.right_text1:
            right_p.append(Paragraph(self.right_text1, right_style))
        if self.right_text2:
            right_p.append(Paragraph(self.right_text2, right_style))

        # Create a 4-column table for the header to prevent overlap and keep logo left
        # Widths: Logo(2.5cm), LeftText(4.5cm), CenterText(9cm), RightText(3cm)
        header_table = Table([[logo_p, left_p, center_p, right_p]], colWidths=[2.5*cm, 4.5*cm, 9*cm, 3*cm])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('ALIGN', (0,0), (0,0), 'LEFT'),
            ('ALIGN', (1,0), (1,0), 'LEFT'),
            ('ALIGN', (2,0), (2,0), 'CENTER'),
            ('ALIGN', (3,0), (3,0), 'RIGHT'),
        ]))
        
        # Draw the table on canvas
        w, h = header_table.wrap(self.width, self.topMargin)
        header_table.drawOn(self.canv, self.leftMargin, self.height + self.topMargin - h)
        
        # Draw footer (Page number)
        self.canv.setFont("Helvetica-Oblique", 7)
        self.canv.drawRightString(self.width + self.leftMargin, 0.5 * cm, f"Page {self.canv.getPageNumber()}")
        
        self.canv.restoreState()


@invigilator_reports_bp.route('/main-duty-report')
def download_main_duty_report_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    if not et:
        return "Entrance Test not found", 404

    f_reg, f_bold, f_ital, f_bi = _ensure_arial_fonts()

    # Exact live Main Duty List Report: Center Wise Staff (Fk_StaffTypeId = 3) with valid Exam Center
    duties = (
        PA_StaffDuties_Trn.query
        .options(
            joinedload(PA_StaffDuties_Trn.exam_center),
            joinedload(PA_StaffDuties_Trn.category),
        )
        .join(PA_StaffDuties_Mst)
        .join(PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id)
        .outerjoin(StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id)
        .filter(
            PA_StaffDuties_Mst.fk_et_id == selected_et,
            db.or_(StaffCategory_Mst.fk_staff_type_id == 3, StaffCategory_Mst.fk_staff_type_id == None),
        )
        .order_by(
            db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
            PA_Exam_Center_Mst.order_by.asc(),
            PA_Exam_Center_Mst.name.asc(),
            db.case((StaffCategory_Mst.category_order == None, 1), else_=0),
            StaffCategory_Mst.category_order.asc(),
            PA_StaffDuties_Trn.rate.desc(),
            PA_StaffDuties_Trn.id.asc(),
        )
        .all()
    )

    # Build room OrderBy lookup from PA_Exam_Center_Trn so Invigilators & Dy. Centre Supdts sort in exact Room order
    center_ids = list({d.fk_exam_center_id for d in duties if d.fk_exam_center_id})
    room_order_by_id = {}
    room_order_by_name = {}
    if center_ids:
        rooms = PA_Exam_Center_Trn.query.filter(PA_Exam_Center_Trn.fk_exam_center_id.in_(center_ids)).all()
        for rm in rooms:
            ord_val = rm.order_by if rm.order_by is not None else 99999
            room_order_by_id[str(rm.id)] = ord_val
            if rm.room_no:
                room_order_by_name[(rm.fk_exam_center_id, rm.room_no.strip().lower())] = ord_val

    def _room_sort_key(duty):
        rids = (getattr(duty, 'room_id', None) or '').strip()
        if rids:
            first_rid = rids.split(',')[0].strip()
            if first_rid in room_order_by_id:
                return (0, room_order_by_id[first_rid], duty.id)
        rno = (duty.room_no or '').strip()
        if rno and rno.upper() != 'ALL':
            first_tok = rno.split(',')[0].strip()
            key = (duty.fk_exam_center_id, first_tok.lower())
            if key in room_order_by_name:
                return (0, room_order_by_name[key], duty.id)
            m = re.match(r'^(\d+)', first_tok)
            if m:
                return (1, int(m.group(1)), duty.id)
            return (2, first_tok.lower(), duty.id)
        return (3, 0, duty.id)

    grouped_duties = collections.OrderedDict()
    for duty in duties:
        center_name = (duty.exam_center.name if duty.exam_center else '').strip() or 'UNASSIGNED CENTER'
        category_name = (duty.category.description if duty.category else '').strip() or 'UNASSIGNED CATEGORY'
        if center_name not in grouped_duties:
            grouped_duties[center_name] = collections.OrderedDict()
        if category_name not in grouped_duties[center_name]:
            grouped_duties[center_name][category_name] = []
        grouped_duties[center_name][category_name].append(duty)

    # Sort items within each category by exact room order (pairs Room 1, Room 2, ..., HALL - 8A, etc.)
    for c_name, cat_dict in grouped_duties.items():
        for cat_name, items in cat_dict.items():
            items.sort(key=_room_sort_key)

    now = datetime.now()
    sess_name = et.session.session_name if et.session else ''
    et_desc = et.description or ''
    et_date_str = et.dated.strftime('%d-%m-%Y') if et.dated else ''
    duty_title = f"Duty List of {et_desc}-[{sess_name}]" if sess_name else f"Duty List of {et_desc}"
    date_str = f"{now.month}/{now.day}/{now.year}"
    time_str = f"{int(now.strftime('%I'))}:{now.strftime('%M:%S %p').lower()}"
    logo_path = get_logo_path()

    def _draw_main_duty_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin

        # Top-Left: Circular CCS HAU University Emblem
        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.68 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        # Center: University Name + Underlined Duty List Title + Underlined ET Date
        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(f_bold, 15.2)
        canv.drawCentredString(cx, ph - 1.28 * cm, "CCS Haryana Agricultural University")

        canv.setFont(f_bold, 10.5)
        y_sub1 = ph - 1.92 * cm
        canv.drawCentredString(cx, y_sub1, duty_title)
        w1 = canv.stringWidth(duty_title, f_bold, 10.5)
        canv.setLineWidth(0.8)
        canv.line(cx - w1 / 2.0, y_sub1 - 1.8, cx + w1 / 2.0, y_sub1 - 1.8)

        if et_date_str:
            y_sub2 = ph - 2.38 * cm
            canv.drawCentredString(cx, y_sub2, et_date_str)
            w2 = canv.stringWidth(et_date_str, f_bold, 10.5)
            canv.line(cx - w2 / 2.0, y_sub2 - 1.8, cx + w2 / 2.0, y_sub2 - 1.8)

        # Top-Right: Date & Time (exact live alignment)
        x_lbl = pw - rm - 2.55 * cm
        x_val = pw - rm - 1.40 * cm
        canv.setFont(f_bi, 8.0)
        canv.drawString(x_lbl, ph - 2.05 * cm, "Date :")
        canv.drawString(x_lbl, ph - 2.48 * cm, "Time :")
        canv.setFont(f_reg, 7.8)
        canv.drawString(x_val, ph - 2.05 * cm, date_str)
        canv.setFont(f_ital, 7.8)
        canv.drawString(x_val, ph - 2.48 * cm, time_str)

        canv.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=3.02 * cm,
        bottomMargin=1.15 * cm,
    )

    st_center = ParagraphStyle('md_center', fontName=f_bold, fontSize=10.0, leading=13, alignment=1, spaceBefore=0, spaceAfter=4)
    st_th = ParagraphStyle('md_th', fontName=f_bold, fontSize=8.6, leading=10.5, alignment=0)
    st_th_c = ParagraphStyle('md_thc', fontName=f_bold, fontSize=8.6, leading=10.5, alignment=1)
    st_cat = ParagraphStyle('md_cat', fontName=f_bold, fontSize=10.0, leading=12.5, alignment=1)
    st_td = ParagraphStyle('md_td', fontName=f_reg, fontSize=8.6, leading=10.8, alignment=0)
    st_td_c = ParagraphStyle('md_tdc', fontName=f_reg, fontSize=8.6, leading=10.8, alignment=1)

    # Exact 6 columns across 19.56 cm usable width (matching live sample proportions bit-by-bit)
    col_widths = [1.16 * cm, 4.35 * cm, 3.55 * cm, 2.15 * cm, 4.75 * cm, 3.60 * cm]

    elements = []
    center_items = list(grouped_duties.items())
    for c_idx, (center_name, cat_dict) in enumerate(center_items):
        elements.append(Paragraph(_esc(center_name.upper()), st_center))

        table_data = [[
            Paragraph("S.No.", st_th_c),
            Paragraph("Name Of Officer/Officials", st_th),
            Paragraph("Department", st_th),
            Paragraph("Staff Type", st_th),
            Paragraph("Duty Room", st_th),
            Paragraph("ContactNo", st_th),
        ]]
        cat_rows = []

        for cat_name, items in cat_dict.items():
            cat_rows.append(len(table_data))
            table_data.append([Paragraph(_esc(cat_name), st_cat), "", "", "", "", ""])

            for idx, duty in enumerate(items, 1):
                table_data.append([
                    Paragraph(str(idx), st_td_c),
                    Paragraph(_esc(duty.staff_name), st_td),
                    Paragraph(_esc(duty.department), st_td),
                    Paragraph('Internal' if duty.emp_id else 'External', st_td),
                    Paragraph(_esc(duty.room_no, 'ALL'), st_td),
                    Paragraph(_esc(duty.contact_no), st_td),
                ])

        t = Table(table_data, colWidths=col_widths, repeatRows=0)
        style_cmds = [
            # Crisp black header box + vertical column separators (white background, black bold text)
            ('BOX', (0, 0), (-1, 0), 0.75, colors.black),
            ('LINEBEFORE', (1, 0), (-1, 0), 0.65, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('TOPPADDING', (0, 0), (-1, 0), 3.5),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 4.0),
            # Data rows: clean horizontal dividers + crisp vertical column lines
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 1), (-1, -1), 3.5),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 5.0),
            ('LINEBELOW', (0, 1), (-1, -1), 0.6, colors.black),
            ('LINEBEFORE', (0, 1), (-1, -1), 0.6, colors.black),
            ('LINEAFTER', (-1, 1), (-1, -1), 0.6, colors.black),
        ]

        # Full-width centered light-gray category bars (exact live #C0C0C0 look, no inner verticals)
        for r_i in cat_rows:
            style_cmds.extend([
                ('SPAN', (0, r_i), (-1, r_i)),
                ('BACKGROUND', (0, r_i), (-1, r_i), colors.HexColor('#C0C0C0')),
                ('ALIGN', (0, r_i), (-1, r_i), 'CENTER'),
                ('VALIGN', (0, r_i), (-1, r_i), 'MIDDLE'),
                ('TOPPADDING', (0, r_i), (-1, r_i), 4.0),
                ('BOTTOMPADDING', (0, r_i), (-1, r_i), 4.5),
                ('LINEABOVE', (0, r_i), (-1, r_i), 0.7, colors.black),
                ('LINEBELOW', (0, r_i), (-1, r_i), 0.7, colors.black),
                ('LINEBEFORE', (0, r_i), (0, r_i), 0.0, colors.white),
                ('LINEAFTER', (-1, r_i), (-1, r_i), 0.0, colors.white),
            ])
            if r_i + 1 < len(table_data):
                style_cmds.append(('NOSPLIT', (0, r_i), (-1, r_i + 1)))

        t.setStyle(TableStyle(style_cmds))
        elements.append(t)

        if c_idx < len(center_items) - 1:
            elements.append(PageBreak())

    if not elements:
        elements.append(Paragraph("No records found.", st_td))

    doc.build(
        elements,
        onFirstPage=_draw_main_duty_header,
        onLaterPages=_draw_main_duty_header,
        canvasmaker=NumberedPageCanvas,
    )
    buffer.seek(0)
    fname = safe_download_filename(f"Main_Duty_Report_{et_desc}.pdf", "Main_Duty_Report.pdf")
    return send_file(buffer, as_attachment=True, download_name=fname, mimetype='application/pdf')


@invigilator_reports_bp.route('/category-wise-report')
def download_category_wise_report_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    if not et:
        return "Entrance Test not found", 404

    f_reg, f_bold, f_ital, f_bi = _ensure_arial_fonts()

    # Exact live Duty List Category Wise: Center-wise staff ordered by Center Order -> Category Order
    duties = (
        PA_StaffDuties_Trn.query
        .options(
            joinedload(PA_StaffDuties_Trn.exam_center),
            joinedload(PA_StaffDuties_Trn.category),
        )
        .join(PA_StaffDuties_Mst)
        .join(PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id)
        .outerjoin(StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id)
        .filter(
            PA_StaffDuties_Mst.fk_et_id == selected_et,
            db.or_(StaffCategory_Mst.fk_staff_type_id == 3, StaffCategory_Mst.fk_staff_type_id == None),
        )
        .order_by(
            db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
            PA_Exam_Center_Mst.order_by.asc(),
            PA_Exam_Center_Mst.name.asc(),
            db.case((StaffCategory_Mst.category_order == None, 1), else_=0),
            StaffCategory_Mst.category_order.asc(),
            PA_StaffDuties_Trn.rate.desc(),
            PA_StaffDuties_Trn.id.asc(),
        )
        .all()
    )

    # Group by (Exam Center, Category) — 1 page break per (Center, Category) matching live 201-page layout
    grouped = collections.OrderedDict()
    for duty in duties:
        center_name = (duty.exam_center.name if duty.exam_center else '').strip() or 'UNASSIGNED'
        category_name = (duty.category.description if duty.category else '').strip() or 'UNASSIGNED CATEGORY'
        key = (center_name, category_name)
        if key not in grouped:
            grouped[key] = []
        grouped[key].append(duty)

    now = datetime.now()
    sess_name = et.session.session_name if et.session else ''
    et_desc = et.description or ''
    date_str = f"{now.month}/{now.day}/{now.year}"
    time_str = f"{int(now.strftime('%I'))}:{now.strftime('%M:%S %p').lower()}"
    logo_path = get_logo_path()

    def _draw_cat_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin

        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.65 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(f_bold, 15.2)
        canv.drawCentredString(cx, ph - 1.25 * cm, "CCS Haryana Agricultural University")

        title_sub = "Duty List Category Wise"
        canv.setFont(f_bold, 11.4)
        y_sub1 = ph - 1.92 * cm
        canv.drawCentredString(cx, y_sub1, title_sub)
        w1 = canv.stringWidth(title_sub, f_bold, 11.4)
        canv.setLineWidth(0.85)
        canv.line(cx - w1 / 2.0, y_sub1 - 1.8, cx + w1 / 2.0, y_sub1 - 1.8)

        if sess_name:
            canv.setFont(f_bold, 10.2)
            canv.drawCentredString(cx, ph - 2.40 * cm, sess_name)

        # Top-Right Date / Time
        x_lbl = pw - rm - 2.85 * cm
        x_val = pw - rm - 1.65 * cm
        canv.setFont(f_bi, 8.0)
        canv.drawString(x_lbl, ph - 1.95 * cm, "Date :")
        canv.drawString(x_lbl, ph - 2.38 * cm, "Time :")
        canv.setFont(f_reg, 7.8)
        canv.drawString(x_val, ph - 1.95 * cm, date_str)
        canv.setFont(f_ital, 7.8)
        canv.drawString(x_val, ph - 2.38 * cm, time_str)

        # Dotted horizontal divider across usable page width
        canv.setStrokeColor(colors.HexColor('#666666'))
        canv.setLineWidth(0.6)
        canv.setDash(1, 3)
        canv.line(lm, ph - 2.85 * cm, pw - rm, ph - 2.85 * cm)
        canv.setDash()
        canv.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=3.05 * cm,
        bottomMargin=1.15 * cm,
    )

    st_cat_hdr = ParagraphStyle('cw_cathdr', fontName=f_bold, fontSize=9.6, leading=12.5, alignment=1, spaceBefore=0, spaceAfter=4)
    st_th = ParagraphStyle('cw_th', fontName=f_bold, fontSize=8.8, leading=11, alignment=0)
    st_th_c = ParagraphStyle('cw_thc', fontName=f_bold, fontSize=8.8, leading=11, alignment=1)
    st_td = ParagraphStyle('cw_td', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=0)
    st_td_c = ParagraphStyle('cw_tdc', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=1)

    # Exact 5 columns across 19.56 cm matching live Category_Wise_Report.pdf
    col_widths = [1.20 * cm, 5.40 * cm, 4.76 * cm, 4.70 * cm, 3.50 * cm]

    from reportlab.platypus import HRFlowable
    elements = []
    group_list = list(grouped.items())
    for g_idx, ((center_name, category_name), items) in enumerate(group_list):
        elements.append(Paragraph(_esc(category_name), st_cat_hdr))
        elements.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor('#999999'), dash=(1, 3), spaceBefore=0, spaceAfter=4))

        table_data = [[
            Paragraph("S.No.", st_th_c),
            Paragraph("Name Of Officer/Officials", st_th),
            Paragraph("Department", st_th),
            Paragraph("Exam Center Name", st_th),
            Paragraph("Contact No.", st_th),
        ]]

        for idx, duty in enumerate(items, 1):
            table_data.append([
                Paragraph(str(idx), st_td_c),
                Paragraph(_esc(duty.staff_name), st_td),
                Paragraph(_esc(duty.department), st_td),
                Paragraph(_esc(center_name.upper()), st_td),
                Paragraph(_esc(duty.contact_no), st_td),
            ])

        t = Table(table_data, colWidths=col_widths, repeatRows=1)
        t.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.75, colors.black),
            ('INNERGRID', (0, 0), (-1, -1), 0.60, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
            ('VALIGN', (0, 1), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, 0), 5.0),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 5.5),
            ('TOPPADDING', (0, 1), (-1, -1), 4.5),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6.0),
            ('LEFTPADDING', (0, 0), (-1, -1), 4.5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4.5),
        ]))
        elements.append(t)

        if g_idx < len(group_list) - 1:
            elements.append(PageBreak())

    if not elements:
        elements.append(Paragraph("No records found.", st_td))

    doc.build(
        elements,
        onFirstPage=_draw_cat_header,
        onLaterPages=_draw_cat_header,
        canvasmaker=NumberedPageCanvas,
    )
    buffer.seek(0)
    fname = safe_download_filename(f"Category_Wise_Report_{et_desc}.pdf", "Category_Wise_Report.pdf")
    return send_file(buffer, as_attachment=True, download_name=fname, mimetype='application/pdf')


@invigilator_reports_bp.route('/dept-wise-report')
def download_dept_wise_report_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    if not et:
        return "Entrance Test not found", 404

    dept_filter = (request.args.get('dept') or '').strip()
    f_reg, f_bold, f_ital, f_bi = _ensure_arial_fonts()

    q = (
        PA_StaffDuties_Trn.query
        .options(
            joinedload(PA_StaffDuties_Trn.exam_center),
            joinedload(PA_StaffDuties_Trn.category),
        )
        .join(PA_StaffDuties_Mst)
        .outerjoin(PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id)
        .outerjoin(StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id)
        .filter(PA_StaffDuties_Mst.fk_et_id == selected_et)
    )
    if dept_filter:
        q = q.filter(PA_StaffDuties_Trn.department == dept_filter)

    duties = q.order_by(
        PA_StaffDuties_Trn.department.asc(),
        db.case((StaffCategory_Mst.category_order == None, 1), else_=0),
        StaffCategory_Mst.category_order.asc(),
        PA_StaffDuties_Trn.id.asc(),
    ).all()

    grouped_duties = collections.OrderedDict()
    for duty in duties:
        dept_name = (duty.department or '').strip() or 'UNASSIGNED DEPARTMENT'
        if dept_name not in grouped_duties:
            grouped_duties[dept_name] = []
        grouped_duties[dept_name].append(duty)

    now = datetime.now()
    sess_name = et.session.session_name if et.session else ''
    et_desc = et.description or ''
    et_title_line = f"{et_desc} [{sess_name}]" if sess_name else et_desc
    et_date_line = f"Entrance Test Date {et.dated.strftime('%d/%m/%Y')}" if et.dated else ''
    date_str = f"{now.month}/{now.day}/{now.year}"
    time_str = f"{int(now.strftime('%I'))}:{now.strftime('%M:%S %p').lower()}"
    logo_path = get_logo_path()

    def _draw_dept_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin

        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.65 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(f_bold, 15.2)
        canv.drawCentredString(cx, ph - 1.25 * cm, "CCS Haryana Agricultural University")

        canv.setFont(f_bold, 11.4)
        y_sub1 = ph - 1.92 * cm
        canv.drawCentredString(cx, y_sub1, et_title_line)
        w1 = canv.stringWidth(et_title_line, f_bold, 11.4)
        canv.setLineWidth(0.85)
        canv.line(cx - w1 / 2.0, y_sub1 - 1.8, cx + w1 / 2.0, y_sub1 - 1.8)

        if et_date_line:
            canv.setFont(f_bold, 10.0)
            canv.drawCentredString(cx, ph - 2.40 * cm, et_date_line)

        # Top-Right Date / Time
        x_lbl = pw - rm - 2.85 * cm
        x_val = pw - rm - 1.65 * cm
        canv.setFont(f_bi, 8.0)
        canv.drawString(x_lbl, ph - 1.95 * cm, "Date :")
        canv.drawString(x_lbl, ph - 2.38 * cm, "Time :")
        canv.setFont(f_reg, 7.8)
        canv.drawString(x_val, ph - 1.95 * cm, date_str)
        canv.setFont(f_ital, 7.8)
        canv.drawString(x_val, ph - 2.38 * cm, time_str)

        # Dotted horizontal divider across usable page width
        canv.setStrokeColor(colors.HexColor('#666666'))
        canv.setLineWidth(0.6)
        canv.setDash(1, 3)
        canv.line(lm, ph - 2.88 * cm, pw - rm, ph - 2.88 * cm)
        canv.setDash()
        canv.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=3.15 * cm,
        bottomMargin=1.15 * cm,
    )

    st_dept_hdr = ParagraphStyle('dw_hdr', fontName='Times-Bold', fontSize=11.8, leading=15, alignment=1, spaceBefore=0, spaceAfter=6)
    st_th = ParagraphStyle('dw_th', fontName=f_bold, fontSize=8.8, leading=11, alignment=0)
    st_th_c = ParagraphStyle('dw_thc', fontName=f_bold, fontSize=8.8, leading=11, alignment=1)
    st_td = ParagraphStyle('dw_td', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=0)
    st_td_c = ParagraphStyle('dw_tdc', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=1)
    st_note = ParagraphStyle('dw_note', fontName='Times-Bold', fontSize=8.8, leading=12, alignment=0, spaceBefore=6, spaceAfter=0)

    # Exact 6 columns matching Department_Wise_Print.pdf (19.56 cm total)
    col_widths = [1.20 * cm, 2.75 * cm, 4.30 * cm, 3.60 * cm, 5.01 * cm, 2.70 * cm]

    elements = []
    dept_list = list(grouped_duties.items())
    for d_idx, (dept_name, items) in enumerate(dept_list):
        elements.append(Paragraph(f"<u>Duty List for the Department/Office of&nbsp; {_esc(dept_name)}</u>", st_dept_hdr))

        table_data = [[
            Paragraph("S.No.", st_th_c),
            Paragraph("Name Of Duty", st_th),
            Paragraph("Name Of Officer/Officials", st_th),
            Paragraph("Designation", st_th),
            Paragraph("Exam Center Name", st_th),
            Paragraph("Signature", st_th),
        ]]

        for idx, duty in enumerate(items, 1):
            center_lbl = (duty.exam_center.name if duty.exam_center else 'UNASSIGNED').upper()
            table_data.append([
                Paragraph(str(idx), st_td_c),
                Paragraph(_esc(duty.category.description if duty.category else ''), st_td),
                Paragraph(_esc(duty.staff_name), st_td),
                Paragraph(_esc(duty.designation), st_td),
                Paragraph(_esc(center_lbl), st_td),
                "",
            ])

        t = Table(table_data, colWidths=col_widths, repeatRows=1)
        style_cmds = [
            ('BOX', (0, 0), (-1, -1), 0.85, colors.black),
            ('LINEBELOW', (0, 0), (-1, 0), 0.80, colors.black),
            ('LINEBEFORE', (1, 0), (-1, -1), 0.70, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
            ('VALIGN', (0, 1), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, 0), 5.0),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 5.5),
            # Generous vertical space for handwritten officer signatures
            ('TOPPADDING', (0, 1), (-1, -1), 6.0),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 16.0),
            ('LEFTPADDING', (0, 0), (-1, -1), 4.5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4.5),
        ]
        # Subtle dotted separator between rows so each officer's signature aligns clearly
        if len(table_data) > 2:
            style_cmds.append(('LINEBELOW', (0, 1), (-1, -2), 0.35, colors.HexColor('#CCCCCC'), 1, (1, 2)))
        t.setStyle(TableStyle(style_cmds))
        elements.append(t)

        elements.append(Paragraph(
            "For duty letter and other details, kindly login your ERP account and check SMS on your registered mobile number, frequently.",
            st_note,
        ))

        if d_idx < len(dept_list) - 1:
            elements.append(PageBreak())

    if not elements:
        elements.append(Paragraph("No records found.", st_td))

    doc.build(
        elements,
        onFirstPage=_draw_dept_header,
        onLaterPages=_draw_dept_header,
        canvasmaker=NumberedPageCanvas,
    )
    buffer.seek(0)
    fname = safe_download_filename(f"Department_Wise_Report_{et_desc}.pdf", "Department_Wise_Report.pdf")
    return send_file(buffer, as_attachment=True, download_name=fname, mimetype='application/pdf')


@invigilator_reports_bp.route('/center-name-list')
def download_center_name_list_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    if not et:
        return "Entrance Test not found", 404

    f_reg, f_bold, f_ital, f_bi = _ensure_arial_fonts()

    centers = (
        PA_Exam_Center_Mst.query
        .filter_by(fk_et_id=selected_et)
        .order_by(
            db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
            PA_Exam_Center_Mst.order_by.asc(),
            PA_Exam_Center_Mst.name.asc(),
        )
        .all()
    )

    now = datetime.now()
    sess_name = et.session.session_name if et.session else ''
    et_desc = et.description or ''
    date_str = f"{now.month}/{now.day}/{now.year}"
    time_str = f"{int(now.strftime('%I'))}:{now.strftime('%M:%S %p').lower()}"
    logo_path = get_logo_path()

    def _draw_center_list_header(canv, doc_obj):
        canv.saveState()
        pw, ph = doc_obj.pagesize
        lm = doc_obj.leftMargin
        rm = doc_obj.rightMargin

        if os.path.isfile(logo_path):
            canv.drawImage(logo_path, lm + 0.05 * cm, ph - 2.65 * cm, width=2.05 * cm, height=2.05 * cm, mask='auto', preserveAspectRatio=True)

        cx = pw / 2.0
        canv.setFillColor(colors.black)
        canv.setFont(f_bold, 15.2)
        canv.drawCentredString(cx, ph - 1.25 * cm, "CCS Haryana Agricultural University")

        sub1 = "Private School / Center Name List"
        canv.setFont(f_bold, 11.4)
        y_sub1 = ph - 1.92 * cm
        canv.drawCentredString(cx, y_sub1, sub1)
        w1 = canv.stringWidth(sub1, f_bold, 11.4)
        canv.setLineWidth(0.85)
        canv.line(cx - w1 / 2.0, y_sub1 - 1.8, cx + w1 / 2.0, y_sub1 - 1.8)

        if sess_name:
            canv.setFont(f_bold, 10.5)
            y_sub2 = ph - 2.40 * cm
            canv.drawCentredString(cx, y_sub2, sess_name)
            w2 = canv.stringWidth(sess_name, f_bold, 10.5)
            canv.line(cx - w2 / 2.0, y_sub2 - 1.8, cx + w2 / 2.0, y_sub2 - 1.8)

        x_lbl = pw - rm - 2.85 * cm
        x_val = pw - rm - 1.65 * cm
        canv.setFont(f_bi, 8.0)
        canv.drawString(x_lbl, ph - 1.95 * cm, "Date :")
        canv.drawString(x_lbl, ph - 2.38 * cm, "Time :")
        canv.setFont(f_reg, 7.8)
        canv.drawString(x_val, ph - 1.95 * cm, date_str)
        canv.setFont(f_ital, 7.8)
        canv.drawString(x_val, ph - 2.38 * cm, time_str)
        canv.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=0.72 * cm,
        rightMargin=0.72 * cm,
        topMargin=2.95 * cm,
        bottomMargin=1.15 * cm,
    )

    st_th = ParagraphStyle('cn_th', fontName=f_bold, fontSize=9.0, leading=11.2, alignment=0)
    st_th_c = ParagraphStyle('cn_thc', fontName=f_bold, fontSize=9.0, leading=11.2, alignment=1)
    st_td = ParagraphStyle('cn_td', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=0)
    st_td_c = ParagraphStyle('cn_tdc', fontName=f_reg, fontSize=8.8, leading=11.2, alignment=1)

    # Exact 3 columns across 19.56 cm with proper text wrapping (fixes live sample right-edge clipping!)
    col_widths = [1.45 * cm, 9.75 * cm, 8.36 * cm]

    table_data = [[
        Paragraph("S.No.", st_th_c),
        Paragraph("Name Of School", st_th),
        Paragraph("Address", st_th),
    ]]

    for idx, center in enumerate(centers, 1):
        table_data.append([
            Paragraph(str(idx), st_td_c),
            Paragraph(_esc(center.name), st_td),
            Paragraph(_esc(center.address), st_td),
        ])

    elements = []
    if centers:
        t = Table(table_data, colWidths=col_widths, repeatRows=1)
        style_cmds = [
            ('BOX', (0, 0), (-1, -1), 0.85, colors.black),
            ('LINEBELOW', (0, 0), (-1, 0), 0.80, colors.black),
            ('LINEBEFORE', (1, 0), (-1, -1), 0.70, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, 0), 4.5),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 5.0),
            ('TOPPADDING', (0, 1), (-1, -1), 4.2),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 4.5),
            ('LEFTPADDING', (0, 0), (-1, -1), 5.0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5.0),
        ]
        # Exact dotted horizontal row dividers matching Private_School___Center_Name_List.pdf
        if len(table_data) > 2:
            style_cmds.append(('LINEBELOW', (0, 1), (-1, -2), 0.55, colors.HexColor('#555555'), 1, (1, 2.5)))
        t.setStyle(TableStyle(style_cmds))
        elements.append(t)
    else:
        elements.append(Paragraph("No records found.", st_td))

    doc.build(
        elements,
        onFirstPage=_draw_center_list_header,
        onLaterPages=_draw_center_list_header,
        canvasmaker=NumberedPageCanvas,
    )
    buffer.seek(0)
    fname = safe_download_filename(f"Private_School_Center_Name_List_{et_desc}.pdf", "Private_School_Center_Name_List.pdf")
    return send_file(buffer, as_attachment=True, download_name=fname, mimetype='application/pdf')


# ─── I-Card Excel (type 2) ────────────────────────────────────────────────────
@invigilator_reports_bp.route('/icard-excel')
def download_icard_excel():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et
    ).order_by(
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "I-Card"

    hdr_font = Font(bold=True, size=11)
    hdr_fill = PatternFill(fill_type='solid', fgColor='2E5090')
    hdr_font_white = Font(bold=True, size=11, color='FFFFFF')
    thin = Side(style='thin')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    left_align = Alignment(horizontal='left', vertical='center', wrap_text=True)

    # Title rows
    ws.merge_cells('A1:H1')
    ws['A1'] = 'CCS Haryana Agricultural University'
    ws['A1'].font = Font(bold=True, size=14)
    ws['A1'].alignment = center_align

    ws.merge_cells('A2:H2')
    et_desc = et.description if et else ''
    session_name = et.session.session_name if et and et.session else ''
    ws['A2'] = f'I-Card Details — {et_desc} [{session_name}]'
    ws['A2'].font = Font(bold=True, size=11)
    ws['A2'].alignment = center_align

    ws.append([])  # blank row

    headers = ['S.No.', 'Name', 'Designation', 'Department', 'Category', 'Exam Center', 'Room No.', 'Contact No.']
    ws.append(headers)
    hdr_row = ws.max_row
    for col_idx, _ in enumerate(headers, 1):
        cell = ws.cell(row=hdr_row, column=col_idx)
        cell.font = hdr_font_white
        cell.fill = hdr_fill
        cell.border = border
        cell.alignment = center_align

    alt_fill = PatternFill(fill_type='solid', fgColor='EEF2FB')
    for idx, duty in enumerate(duties, 1):
        row = [
            idx,
            duty.staff_name or '',
            duty.designation or '',
            duty.department or '',
            duty.category.description if duty.category else '',
            duty.exam_center.name if duty.exam_center else '',
            duty.room_no or 'ALL',
            duty.contact_no or '',
        ]
        ws.append(row)
        data_row = ws.max_row
        fill = alt_fill if idx % 2 == 0 else None
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=data_row, column=col_idx)
            cell.border = border
            cell.alignment = left_align
            if fill:
                cell.fill = fill

    col_widths = [6, 28, 22, 28, 22, 28, 12, 16]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"ICard_{et_desc}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ─── Date Wise Attendance (type 6) ───────────────────────────────────────────
@invigilator_reports_bp.route('/date-wise-attendance')
def download_date_wise_attendance_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et
    ).order_by(
        PA_StaffDuties_Trn.from_date.asc(),
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    # Group by from_date (or ET date if from_date is empty)
    grouped = collections.defaultdict(list)
    et_date_str = et.dated.strftime('%d-%m-%Y') if et and et.dated else 'N/A'
    for duty in duties:
        key = duty.from_date or et_date_str
        grouped[key].append(duty)

    now = datetime.now()
    buffer = io.BytesIO()
    doc = HeaderFooterDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=1*cm, rightMargin=1*cm, topMargin=4.5*cm, bottomMargin=1*cm,
        title_text="CCS Haryana Agricultural University",
        sub_title_text=et.session.session_name if et and et.session else '',
        left_text=f"Date Wise Attendance — {et.description if et else ''}",
        right_text1=f"Date : {now.strftime('%m/%d/%Y')}",
        right_text2=f"Time : {now.strftime('%I:%M:%S %p').lower()}"
    )

    elements = []
    styles = getSampleStyleSheet()
    date_heading_style = ParagraphStyle('DateHeading', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=11, spaceBefore=12, spaceAfter=4)
    cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.9)

    for date_key in sorted(grouped.keys()):
        items = grouped[date_key]
        elements.append(Paragraph(f"Date: {date_key}  ({len(items)} Staff)", date_heading_style))

        table_data = [[
            Paragraph("<b>S.No.</b>", cell_style),
            Paragraph("<b>Name</b>", cell_style),
            Paragraph("<b>Department</b>", cell_style),
            Paragraph("<b>Designation</b>", cell_style),
            Paragraph("<b>Category</b>", cell_style),
            Paragraph("<b>Exam Center</b>", cell_style),
            Paragraph("<b>Signature</b>", cell_style),
        ]]
        for idx, duty in enumerate(items, 1):
            table_data.append([
                Paragraph(str(idx), cell_style),
                Paragraph(duty.staff_name or '', cell_style),
                Paragraph(duty.department or '', cell_style),
                Paragraph(duty.designation or '', cell_style),
                Paragraph(duty.category.description if duty.category else '', cell_style),
                Paragraph(duty.exam_center.name if duty.exam_center else '', cell_style),
                "",
            ])

        t = Table(table_data, colWidths=[1.3*cm, 4.5*cm, 4*cm, 3.5*cm, 3*cm, 3.5*cm, 2.2*cm], repeatRows=1)
        t.setStyle(TableStyle([
            ('BOX', (0,0), (-1,-1), 1, colors.black),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.black),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('ALIGN', (0,0), (0,-1), 'CENTER'),
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2e5090')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ]))
        elements.append(t)
        elements.append(PageBreak())

    if not elements:
        elements.append(Paragraph("No records found.", styles['Normal']))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"Date_Wise_Attendance_{et.description}.pdf",
                     mimetype='application/pdf')


# ─── Remuneration Wise Report (type 7) ───────────────────────────────────────
@invigilator_reports_bp.route('/remuneration-wise')
def download_remuneration_wise_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et
    ).order_by(
        PA_StaffDuties_Trn.remuneration_type.asc(),
        PA_StaffDuties_Trn.rate.desc(),
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    grouped = collections.defaultdict(list)
    for duty in duties:
        key = duty.remuneration_type or 'UNSPECIFIED'
        grouped[key].append(duty)

    now = datetime.now()
    buffer = io.BytesIO()
    doc = HeaderFooterDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=1*cm, rightMargin=1*cm, topMargin=4.5*cm, bottomMargin=1*cm,
        title_text="CCS Haryana Agricultural University",
        sub_title_text=et.session.session_name if et and et.session else '',
        left_text=f"Remuneration Wise Report — {et.description if et else ''}",
        right_text1=f"Date : {now.strftime('%m/%d/%Y')}",
        right_text2=f"Time : {now.strftime('%I:%M:%S %p').lower()}"
    )

    elements = []
    styles = getSampleStyleSheet()
    grp_style = ParagraphStyle('GrpHeading', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=11, spaceBefore=12, spaceAfter=4)
    cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.9)

    for rem_type, items in grouped.items():
        total_amount = sum((float(d.amount) if d.amount else 0) for d in items)
        elements.append(Paragraph(f"Remuneration Type: {rem_type}  |  Total Staff: {len(items)}  |  Total Amount: {total_amount:,.2f}", grp_style))

        table_data = [[
            Paragraph("<b>S.No.</b>", cell_style),
            Paragraph("<b>Name</b>", cell_style),
            Paragraph("<b>Department</b>", cell_style),
            Paragraph("<b>Category</b>", cell_style),
            Paragraph("<b>Exam Center</b>", cell_style),
            Paragraph("<b>Rate</b>", cell_style),
            Paragraph("<b>Amount</b>", cell_style),
        ]]
        for idx, duty in enumerate(items, 1):
            table_data.append([
                Paragraph(str(idx), cell_style),
                Paragraph(duty.staff_name or '', cell_style),
                Paragraph(duty.department or '', cell_style),
                Paragraph(duty.category.description if duty.category else '', cell_style),
                Paragraph(duty.exam_center.name if duty.exam_center else '', cell_style),
                Paragraph(str(duty.rate or ''), cell_style),
                Paragraph(str(duty.amount or ''), cell_style),
            ])
        # Total row
        table_data.append([
            "", Paragraph("<b>TOTAL</b>", cell_style), "", "", "", "",
            Paragraph(f"<b>{total_amount:,.2f}</b>", cell_style),
        ])

        t = Table(table_data, colWidths=[1.3*cm, 4.5*cm, 4*cm, 3*cm, 3.5*cm, 2*cm, 2.7*cm], repeatRows=1)
        t.setStyle(TableStyle([
            ('BOX', (0,0), (-1,-1), 1, colors.black),
            ('INNERGRID', (0,0), (-1,-1), 0.5, colors.black),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('ALIGN', (0,0), (0,-1), 'CENTER'),
            ('ALIGN', (5,0), (6,-1), 'RIGHT'),
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2e5090')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor('#d0d8f0')),
        ]))
        elements.append(t)
        elements.append(PageBreak())

    if not elements:
        elements.append(Paragraph("No records found.", styles['Normal']))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"Remuneration_Wise_{et.description}.pdf",
                     mimetype='application/pdf')


# ─── Contact List (type 8) ────────────────────────────────────────────────────
@invigilator_reports_bp.route('/contact-list')
def download_contact_list_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et
    ).order_by(
        PA_Exam_Center_Mst.order_by.asc(),
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    now = datetime.now()
    buffer = io.BytesIO()
    doc = HeaderFooterDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=1*cm, rightMargin=1*cm, topMargin=4.5*cm, bottomMargin=1*cm,
        title_text="CCS Haryana Agricultural University",
        sub_title_text=et.session.session_name if et and et.session else '',
        left_text=f"Contact List — {et.description if et else ''}",
        left_sub_text=et.dated.strftime('%d-%m-%Y') if et and et.dated else '',
        right_text1=f"Date : {now.strftime('%m/%d/%Y')}",
        right_text2=f"Time : {now.strftime('%I:%M:%S %p').lower()}"
    )

    elements = []
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.9)

    table_data = [[
        Paragraph("<b>S.No.</b>", cell_style),
        Paragraph("<b>Name</b>", cell_style),
        Paragraph("<b>Designation</b>", cell_style),
        Paragraph("<b>Department</b>", cell_style),
        Paragraph("<b>Category</b>", cell_style),
        Paragraph("<b>Exam Center</b>", cell_style),
        Paragraph("<b>Contact No.</b>", cell_style),
    ]]
    for idx, duty in enumerate(duties, 1):
        table_data.append([
            Paragraph(str(idx), cell_style),
            Paragraph(duty.staff_name or '', cell_style),
            Paragraph(duty.designation or '', cell_style),
            Paragraph(duty.department or '', cell_style),
            Paragraph(duty.category.description if duty.category else '', cell_style),
            Paragraph(duty.exam_center.name if duty.exam_center else '', cell_style),
            Paragraph(duty.contact_no or '', cell_style),
        ])

    t = Table(table_data, colWidths=[1.3*cm, 4*cm, 3.5*cm, 3.5*cm, 2.8*cm, 3.2*cm, 2.7*cm], repeatRows=1)
    t.setStyle(TableStyle([
        ('BOX', (0,0), (-1,-1), 1, colors.black),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('ALIGN', (0,0), (0,-1), 'CENTER'),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2e5090')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#eef2fb')]),
    ]))
    elements.append(t)

    if not duties:
        elements.append(Paragraph("No records found.", styles['Normal']))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"Contact_List_{et.description}.pdf",
                     mimetype='application/pdf')


# ─── Control Room Staff List (type 9) ────────────────────────────────────────
@invigilator_reports_bp.route('/control-room-staff')
def download_control_room_staff_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    # Filter staff whose category description contains "control" (case-insensitive)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et,
        StaffCategory_Mst.description.ilike('%control%')
    ).order_by(
        StaffCategory_Mst.category_order.asc(),
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    # Fallback: if no "control" category, get all duties for the ET
    if not duties:
        duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
            PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
        ).outerjoin(
            StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
        ).filter(
            PA_StaffDuties_Mst.fk_et_id == selected_et,
            PA_StaffDuties_Trn.room_no.ilike('%control%')
        ).order_by(PA_StaffDuties_Trn.staff_name.asc()).all()

    now = datetime.now()
    buffer = io.BytesIO()
    doc = HeaderFooterDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=1*cm, rightMargin=1*cm, topMargin=4.5*cm, bottomMargin=1*cm,
        title_text="CCS Haryana Agricultural University",
        sub_title_text=et.session.session_name if et and et.session else '',
        left_text=f"Control Room Staff List — {et.description if et else ''}",
        left_sub_text=et.dated.strftime('%d-%m-%Y') if et and et.dated else '',
        right_text1=f"Date : {now.strftime('%m/%d/%Y')}",
        right_text2=f"Time : {now.strftime('%I:%M:%S %p').lower()}"
    )

    elements = []
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.9)

    table_data = [[
        Paragraph("<b>S.No.</b>", cell_style),
        Paragraph("<b>Name</b>", cell_style),
        Paragraph("<b>Designation</b>", cell_style),
        Paragraph("<b>Department</b>", cell_style),
        Paragraph("<b>Category</b>", cell_style),
        Paragraph("<b>Contact No.</b>", cell_style),
        Paragraph("<b>Signature</b>", cell_style),
    ]]
    for idx, duty in enumerate(duties, 1):
        table_data.append([
            Paragraph(str(idx), cell_style),
            Paragraph(duty.staff_name or '', cell_style),
            Paragraph(duty.designation or '', cell_style),
            Paragraph(duty.department or '', cell_style),
            Paragraph(duty.category.description if duty.category else '', cell_style),
            Paragraph(duty.contact_no or '', cell_style),
            "",
        ])

    t = Table(table_data, colWidths=[1.3*cm, 4.5*cm, 3.5*cm, 3.5*cm, 3*cm, 2.7*cm, 2.5*cm], repeatRows=1)
    t.setStyle(TableStyle([
        ('BOX', (0,0), (-1,-1), 1, colors.black),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('ALIGN', (0,0), (0,-1), 'CENTER'),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2e5090')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#eef2fb')]),
    ]))
    elements.append(t)

    if not duties:
        elements.append(Paragraph("No control room staff found for this ET.", styles['Normal']))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"Control_Room_Staff_{et.description}.pdf",
                     mimetype='application/pdf')


# ─── Duty Assigned Report (type 10) ──────────────────────────────────────────
@invigilator_reports_bp.route('/duty-assigned-report')
def download_duty_assigned_pdf():
    selected_et = request.args.get('et_id', type=int)
    if not selected_et:
        return "No ET selected", 400

    et = PA_ET_Master.query.get(selected_et)
    duties = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == selected_et
    ).order_by(
        PA_Exam_Center_Mst.order_by.asc(),
        StaffCategory_Mst.category_order.asc(),
        PA_StaffDuties_Trn.staff_name.asc()
    ).all()

    now = datetime.now()
    buffer = io.BytesIO()
    doc = HeaderFooterDocTemplate(
        buffer,
        pagesize=portrait(A4),
        leftMargin=1*cm, rightMargin=1*cm, topMargin=4.5*cm, bottomMargin=1*cm,
        title_text="CCS Haryana Agricultural University",
        sub_title_text=f"{et.session.session_name if et and et.session else ''} — Duty Assigned Report",
        left_text=f"{et.description if et else ''}",
        left_sub_text=et.dated.strftime('%d-%m-%Y') if et and et.dated else '',
        right_text1=f"Date : {now.strftime('%m/%d/%Y')}",
        right_text2=f"Time : {now.strftime('%I:%M:%S %p').lower()}"
    )

    elements = []
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontName='Helvetica', fontSize=8.9)

    table_data = [[
        Paragraph("<b>S.No.</b>", cell_style),
        Paragraph("<b>Name</b>", cell_style),
        Paragraph("<b>Department</b>", cell_style),
        Paragraph("<b>Designation</b>", cell_style),
        Paragraph("<b>Category</b>", cell_style),
        Paragraph("<b>Exam Center</b>", cell_style),
        Paragraph("<b>Room</b>", cell_style),
        Paragraph("<b>Type</b>", cell_style),
    ]]
    for idx, duty in enumerate(duties, 1):
        table_data.append([
            Paragraph(str(idx), cell_style),
            Paragraph(duty.staff_name or '', cell_style),
            Paragraph(duty.department or '', cell_style),
            Paragraph(duty.designation or '', cell_style),
            Paragraph(duty.category.description if duty.category else '', cell_style),
            Paragraph(duty.exam_center.name if duty.exam_center else '', cell_style),
            Paragraph(duty.room_no or 'ALL', cell_style),
            Paragraph('Internal' if duty.emp_id else 'External', cell_style),
        ])

    t = Table(table_data, colWidths=[1.3*cm, 4*cm, 3.5*cm, 3*cm, 2.5*cm, 3*cm, 1.8*cm, 2*cm], repeatRows=1)
    t.setStyle(TableStyle([
        ('BOX', (0,0), (-1,-1), 1, colors.black),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.black),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('ALIGN', (0,0), (0,-1), 'CENTER'),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#2e5090')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#eef2fb')]),
    ]))
    elements.append(t)

    if not duties:
        elements.append(Paragraph("No records found.", styles['Normal']))

    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f"Duty_Assigned_{et.description}.pdf",
                     mimetype='application/pdf')
