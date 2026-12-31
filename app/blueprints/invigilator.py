from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file, jsonify, session, current_app
from app import db
from app.models import PA_ET_Master, AcademicSession, PA_Exam_Center_Mst, PA_Exam_Center_Trn, StaffType_Mst, StaffCategory_Mst, PA_ExternalStaff_Trn, PA_Exemption_Mst, PA_Exemption_Detail, PA_StaffDuties_Mst, PA_StaffDuties_Trn
from datetime import datetime
import csv
import io
import json
import os
import re
import collections
from app.utils_pdf import render_to_pdf
from app.pdf_duty_letter_generator import generate_duty_letters_pdf
from app.security import ALLOWED_DOC_EXTENSIONS, safe_download_filename, sanitize_excel_cell, validate_upload_file
from app.erp_staff_service import (
    dispatch_duty_letters_to_portal,
    ensure_portal_dispatch_table,
    get_dispatch_status_map,
    get_erp_filter_masters,
    search_erp_employees,
)
from sqlalchemy import text
from sqlalchemy.orm import joinedload

invigilator_bp = Blueprint('invigilator', __name__, url_prefix='/invigilator')

def get_pagination(query, per_page=10):
    page = request.args.get('page', 1, type=int)
    return query.paginate(page=page, per_page=per_page)


@invigilator_bp.before_request
def check_admin_auth():
    from flask import session, redirect, url_for, flash, request
    if not session.get('user_id'):
        if request.endpoint and 'login' not in request.endpoint:
            flash('Please login to access this section.', 'error')
            return redirect(url_for('main.login'))

@invigilator_bp.route('/et-master', methods=['GET', 'POST'])
def et_master():
    edit_id = request.args.get('edit_id', type=int)
    edit_et = PA_ET_Master.query.get(edit_id) if edit_id else None
    
    selected_session_id = request.args.get('filter_session_id', type=int)

    if request.method == 'POST':
        try:
            et_id = request.form.get('et_id')
            session_id = request.form.get('session_id')
            description = request.form.get('description')
            dated_str = request.form.get('dated')
            remarks = request.form.get('remarks')
            letter_no = request.form.get('letter_no')
            letter_date_str = request.form.get('letter_date')

            dated = datetime.strptime(dated_str, '%Y-%m-%d') if dated_str else None
            letter_date = datetime.strptime(letter_date_str, '%Y-%m-%d') if letter_date_str else None

            if not session_id or not description or not dated_str or not letter_no or not letter_date_str:
                flash('Please fill all mandatory fields.', 'error')
                return redirect(url_for('invigilator.et_master'))

            if et_id:
                # Update
                et = PA_ET_Master.query.get(et_id)
                if et:
                    et.fk_session_id = session_id
                    et.description = description
                    et.dated = dated
                    et.remarks = remarks
                    et.letter_no = letter_no
                    et.letter_date = letter_date
                    flash('ET details updated successfully!', 'success')
            else:
                # Insert
                max_id = db.session.query(db.func.max(PA_ET_Master.id)).scalar() or 0
                new_et = PA_ET_Master(
                    id=max_id + 1,
                    fk_session_id=session_id,
                    description=description,
                    dated=dated,
                    remarks=remarks,
                    letter_no=letter_no,
                    letter_date=letter_date
                )
                db.session.add(new_et)
                flash('ET details saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.et_master', filter_session_id=selected_session_id))
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    # GET request data - Limit to last 2 sessions
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).limit(2).all()
    
    # Ensure selected_session_id is an int if it exists
    if selected_session_id:
        selected_session_id = int(selected_session_id)
    elif edit_et:
        selected_session_id = edit_et.fk_session_id

    # Pagination with filtering and sorting by dated
    page = request.args.get('page', 1, type=int)
    ets = []
    pagination = None

    if selected_session_id:
        query = PA_ET_Master.query.filter_by(fk_session_id=selected_session_id)
        pagination = query.order_by(PA_ET_Master.dated.desc()).paginate(page=page, per_page=10, error_out=False)
        ets = pagination.items

    return render_template('invigilator/et_master.html', 
                           sessions=sessions, 
                           ets=ets, 
                           edit_et=edit_et, 
                           pagination=pagination,
                           selected_session_id=selected_session_id)

@invigilator_bp.route('/delete-et-master/<int:id>')
def delete_et_master(id):
    try:
        et = PA_ET_Master.query.get_or_404(id)
        db.session.delete(et)
        db.session.commit()
        flash('Entrance Test deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this Entrance Test as it is used in other records.', 'error')
    return redirect(url_for('invigilator.et_master'))

@invigilator_bp.route('/exam-center-master', methods=['GET', 'POST'])
def exam_center_master():
    edit_id = request.args.get('edit_id', type=int)
    edit_center = PA_Exam_Center_Mst.query.get(edit_id) if edit_id else None
    
    selected_session_id = request.args.get('filter_session_id', type=int)
    selected_et_id = request.args.get('filter_et_id', type=int)
    
    if request.method == 'POST':
        try:
            center_id = request.form.get('center_id')
            session_id = request.form.get('session_id')
            et_id = request.form.get('et_id')
            name = request.form.get('name')
            code = request.form.get('code')
            center_type = request.form.get('center_type')
            address = request.form.get('address')
            is_active = 'is_active' in request.form
            order_by = request.form.get('order_by')
            
            # Rooms JSON parsing
            rooms_data = request.form.get('rooms_data')
            rooms = json.loads(rooms_data) if rooms_data else []

            if not session_id or not et_id or not name or not address:
                flash('Please fill all mandatory fields.', 'error')
                return redirect(url_for('invigilator.exam_center_master', filter_session_id=selected_session_id, filter_et_id=selected_et_id))
                
            # Validate session and ET exist
            if not AcademicSession.query.get(session_id):
                flash('Invalid Academic Session selected.', 'error')
                return redirect(url_for('invigilator.exam_center_master', filter_session_id=selected_session_id, filter_et_id=selected_et_id))
            if not PA_ET_Master.query.get(et_id):
                flash('Invalid Entrance Test selected.', 'error')
                return redirect(url_for('invigilator.exam_center_master', filter_session_id=selected_session_id, filter_et_id=selected_et_id))
                
            if center_id:
                # Update
                center = PA_Exam_Center_Mst.query.get(center_id)
                if center:
                    center.fk_session_id = session_id
                    center.fk_et_id = et_id
                    center.name = name
                    center.code = code
                    center.center_type = center_type if center_type else None
                    center.address = address
                    center.is_active = is_active
                    center.order_by = order_by if order_by else None
                    
                    # Update rooms - wipe and re-insert for simplicity
                    PA_Exam_Center_Trn.query.filter_by(fk_exam_center_id=center_id).delete()
                    for room in rooms:
                        new_room = PA_Exam_Center_Trn(
                            fk_exam_center_id=center_id,
                            room_no=room.get('room_no'),
                            room_capacity=room.get('room_capacity'),
                            no_row=room.get('no_row'),
                            no_column=room.get('no_column'),
                            room_location=room.get('room_location'),
                            paper_dist=room.get('paper_dist'),
                            order_by=room.get('order_by')
                        )
                        db.session.add(new_room)
                    flash('Exam Center updated successfully!', 'success')
            else:
                # Insert
                max_id = db.session.query(db.func.max(PA_Exam_Center_Mst.id)).scalar() or 0
                new_center = PA_Exam_Center_Mst(
                    id=max_id + 1,
                    fk_session_id=session_id,
                    fk_et_id=et_id,
                    name=name,
                    code=code,
                    center_type=center_type if center_type else None,
                    address=address,
                    is_active=is_active,
                    order_by=order_by if order_by else None
                )
                db.session.add(new_center)
                db.session.flush() # Get the new ID
                
                for room in rooms:
                    new_room = PA_Exam_Center_Trn(
                        fk_exam_center_id=new_center.id,
                        room_no=room.get('room_no'),
                        room_capacity=room.get('room_capacity'),
                        no_row=room.get('no_row'),
                        no_column=room.get('no_column'),
                        room_location=room.get('room_location'),
                        paper_dist=room.get('paper_dist'),
                        order_by=room.get('order_by')
                    )
                    db.session.add(new_room)
                flash('Exam Center saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.exam_center_master', filter_session_id=session_id, filter_et_id=et_id))
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    # GET request data - Limit to last 2 sessions
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).limit(2).all()
    
    if selected_session_id:
        selected_session_id = int(selected_session_id)
    elif edit_center:
        selected_session_id = edit_center.fk_session_id
    elif sessions:
        selected_session_id = sessions[0].id

    # Get ETs for the selected session
    ets = PA_ET_Master.query.filter_by(fk_session_id=selected_session_id).order_by(PA_ET_Master.dated.desc()).all()
    
    if selected_et_id:
        selected_et_id = int(selected_et_id)
    elif edit_center:
        selected_et_id = edit_center.fk_et_id

    # Pre-load rooms for edit mode
    existing_rooms_json = "[]"
    if edit_center and edit_center.rooms:
        existing_rooms = [{
            'room_no': r.room_no,
            'room_capacity': r.room_capacity,
            'no_row': r.no_row,
            'no_column': r.no_column,
            'room_location': r.room_location,
            'paper_dist': r.paper_dist,
            'order_by': r.order_by
        } for r in edit_center.rooms]
        existing_rooms_json = json.dumps(existing_rooms)

    page = request.args.get('page', 1, type=int)
    centers = []
    pagination = None
    if selected_et_id:
        query = PA_Exam_Center_Mst.query.filter_by(fk_et_id=selected_et_id)
        pagination = query.order_by(PA_Exam_Center_Mst.name.asc()).paginate(page=page, per_page=10, error_out=False)
        centers = pagination.items

    paper_distributions = []
    try:
        from sqlalchemy import text
        dist_res = db.session.execute(text("SELECT PatternName FROM PA_PaperDistribution_Mst ORDER BY Pk_PatternID ASC")).fetchall()
        if dist_res:
            paper_distributions = [r[0] for r in dist_res]
        else:
            paper_distributions = ['Sequential Distribution', 'Zig Zag', 'Row Wise', 'Column Wise']
    except Exception as e:
        paper_distributions = ['Sequential Distribution', 'Zig Zag', 'Row Wise', 'Column Wise']

    return render_template('invigilator/exam_center_master.html',
                           sessions=sessions,
                           ets=ets,
                           centers=centers,
                           edit_center=edit_center,
                           existing_rooms_json=existing_rooms_json,
                           paper_distributions=paper_distributions,
                           pagination=pagination,
                           selected_session_id=selected_session_id,
                           selected_et_id=selected_et_id)

@invigilator_bp.route('/delete-exam-center/<int:id>')
def delete_exam_center(id):
    try:
        center = PA_Exam_Center_Mst.query.get_or_404(id)
        db.session.delete(center)
        db.session.commit()
        flash('Exam Center deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this Exam Center as it is used in other records.', 'error')
    return redirect(url_for('invigilator.exam_center_master'))

@invigilator_bp.route('/exam-center-copy', methods=['GET', 'POST'])
def exam_center_copy():
    if request.method == 'POST':
        try:
            source_session_id = request.form.get('source_session_id')
            source_et_id = request.form.get('source_et_id')
            dest_session_id = request.form.get('dest_session_id')
            dest_et_id = request.form.get('dest_et_id')
            center_ids = request.form.getlist('center_ids') # list of checked center IDs
            
            # Print for debugging
            print(f"DEBUG: Form center_ids: {center_ids}")
            
            if not all([source_session_id, source_et_id, dest_session_id, dest_et_id]):
                flash('Please select both source and destination configurations.', 'error')
                return redirect(url_for('invigilator.exam_center_copy'))
                
            # Validate session and ET exist
            if not AcademicSession.query.get(source_session_id) or not AcademicSession.query.get(dest_session_id):
                flash('Invalid Academic Session selected.', 'error')
                return redirect(url_for('invigilator.exam_center_copy'))
            if not PA_ET_Master.query.get(source_et_id) or not PA_ET_Master.query.get(dest_et_id):
                flash('Invalid Entrance Test selected.', 'error')
                return redirect(url_for('invigilator.exam_center_copy'))
                
            if source_et_id == dest_et_id:
                flash('Source and Destination Entrance Tests cannot be the same.', 'error')
                return redirect(url_for('invigilator.exam_center_copy'))
                
            if not center_ids:
                flash('Please select at least one Exam Center to copy.', 'error')
                return redirect(url_for('invigilator.exam_center_copy'))
                
            # Copy logic
            centers_to_copy = PA_Exam_Center_Mst.query.filter(PA_Exam_Center_Mst.id.in_(center_ids)).all()
            max_center_id = db.session.query(db.func.max(PA_Exam_Center_Mst.id)).scalar() or 0
            
            copied_count = 0
            for center in centers_to_copy:
                # Check if already exists in dest to avoid duplicate (optional business logic, but good practice)
                existing = PA_Exam_Center_Mst.query.filter_by(fk_et_id=dest_et_id, name=center.name).first()
                if existing:
                    continue # Skip
                    
                max_center_id += 1
                new_center = PA_Exam_Center_Mst(
                    id=max_center_id,
                    fk_session_id=dest_session_id,
                    fk_et_id=dest_et_id,
                    name=center.name,
                    code=center.code,
                    center_type=center.center_type,
                    address=center.address,
                    is_active=center.is_active,
                    order_by=center.order_by
                )
                db.session.add(new_center)
                db.session.flush() # Needed for getting new_center.id
                
                # Copy rooms
                for room in center.rooms:
                    new_room = PA_Exam_Center_Trn(
                        fk_exam_center_id=new_center.id,
                        room_no=room.room_no,
                        room_capacity=room.room_capacity,
                        no_row=room.no_row,
                        no_column=room.no_column,
                        room_location=room.room_location,
                        paper_dist=room.paper_dist,
                        order_by=room.order_by
                    )
                    db.session.add(new_room)
                copied_count += 1
                
            db.session.commit()
            if copied_count > 0:
                flash(f'Successfully copied {copied_count} Exam Centers with their rooms.', 'success')
            else:
                flash('No centers were copied (they might already exist in the destination).', 'info')
                
            return redirect(url_for('invigilator.exam_center_copy'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    # For initial load, we just pass the sessions. The ETs and Centers would ideally be fetched via AJAX based on session selection. 
    # For simplicity and mimicking classic ASP.NET without heavy JS refactoring right away, we can pass all and filter in JS, or do postbacks.
    # Given the standard approach, passing all and letting JS filter is smooth for small datasets.
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).all()
    ets = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()
    centers = PA_Exam_Center_Mst.query.order_by(PA_Exam_Center_Mst.name.asc()).all()

    return render_template('invigilator/exam_center_copy.html', sessions=sessions, ets=ets, all_centers=centers)

@invigilator_bp.route('/staff-type-master', methods=['GET', 'POST'])
def staff_type_master():
    edit_id = request.args.get('edit_id', type=int)
    edit_type = StaffType_Mst.query.get(edit_id) if edit_id else None

    if request.method == 'POST':
        try:
            type_id = request.form.get('type_id')
            description = request.form.get('description')

            if not description:
                flash('Description is required.', 'error')
                return redirect(url_for('invigilator.staff_type_master'))

            if type_id:
                staff_type = StaffType_Mst.query.get(type_id)
                if staff_type:
                    staff_type.description = description
                    flash('Staff Type updated successfully!', 'success')
            else:
                max_id = db.session.query(db.func.max(StaffType_Mst.id)).scalar() or 0
                new_type = StaffType_Mst(
                    id=max_id + 1,
                    description=description
                )
                db.session.add(new_type)
                flash('Staff Type saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.staff_type_master'))
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    page = request.args.get('page', 1, type=int)
    pagination = StaffType_Mst.query.order_by(StaffType_Mst.description.asc()).paginate(page=page, per_page=10, error_out=False)
    types = pagination.items

    return render_template('invigilator/staff_type_master.html', types=types, edit_type=edit_type, pagination=pagination)

@invigilator_bp.route('/delete-staff-type/<int:id>')
def delete_staff_type(id):
    try:
        staff_type = StaffType_Mst.query.get_or_404(id)
        db.session.delete(staff_type)
        db.session.commit()
        flash('Staff Type deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this Staff Type as it is used in other records.', 'error')
    return redirect(url_for('invigilator.staff_type_master'))

@invigilator_bp.route('/staff-category-master', methods=['GET', 'POST'])
def staff_category_master():
    edit_id = request.args.get('edit_id', type=int)
    edit_category = StaffCategory_Mst.query.get(edit_id) if edit_id else None

    # Handle filters for GET request (and persisted through POST via hidden fields or just re-evaluating)
    search_staff_type_id = request.args.get('search_staff_type_id', type=int)

    if request.method == 'POST':
        try:
            category_id = request.form.get('category_id')
            description = request.form.get('description')
            staff_type_id = request.form.get('staff_type_id')
            amount = request.form.get('amount')
            category_order = request.form.get('category_order')

            if not description or not staff_type_id:
                flash('Description and Staff Type are mandatory.', 'error')
                return redirect(url_for('invigilator.staff_category_master'))
                
            # Validate Staff Type exists
            if not StaffType_Mst.query.get(staff_type_id):
                flash('Invalid Staff Type selected.', 'error')
                return redirect(url_for('invigilator.staff_category_master'))

            if category_id:
                # Update
                category = StaffCategory_Mst.query.get(category_id)
                if category:
                    category.description = description
                    category.fk_staff_type_id = staff_type_id
                    category.amount = amount if amount else None
                    category.category_order = category_order if category_order else None
                    flash('Staff Category updated successfully!', 'success')
            else:
                # Insert
                max_id = db.session.query(db.func.max(StaffCategory_Mst.id)).scalar() or 0
                new_category = StaffCategory_Mst(
                    id=max_id + 1,
                    description=description,
                    fk_staff_type_id=staff_type_id,
                    amount=amount if amount else None,
                    category_order=category_order if category_order else None
                )
                db.session.add(new_category)
                flash('Staff Category saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.staff_category_master'))
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    # GET request data
    staff_types = StaffType_Mst.query.order_by(StaffType_Mst.description.asc()).all()

    query = StaffCategory_Mst.query
    if search_staff_type_id:
        query = query.filter_by(fk_staff_type_id=search_staff_type_id)

    page = request.args.get('page', 1, type=int)
    pagination = query.order_by(StaffCategory_Mst.category_order.asc(), StaffCategory_Mst.description.asc()).paginate(page=page, per_page=10, error_out=False)
    categories = pagination.items

    return render_template('invigilator/staff_category_master.html', 
                           staff_types=staff_types, 
                           categories=categories, 
                           edit_category=edit_category, 
                           pagination=pagination,
                           search_staff_type_id=search_staff_type_id)

@invigilator_bp.route('/delete-staff-category/<int:id>')
def delete_staff_category(id):
    try:
        category = StaffCategory_Mst.query.get_or_404(id)
        db.session.delete(category)
        db.session.commit()
        flash('Staff Category deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this Staff Category as it is used in other records.', 'error')
    return redirect(url_for('invigilator.staff_category_master'))

def _build_external_staff_sample_xlsx() -> bytes:
    """Build the official External Staff bulk-upload .xlsx template."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Border, Side, Alignment

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "External Staff"

    headers = ['Sr. No.', 'Name', 'Department', 'Designation', 'Contact No']
    header_font = Font(bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='2D5A27', end_color='2D5A27', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='BFBFBF'),
        right=Side(style='thin', color='BFBFBF'),
        top=Side(style='thin', color='BFBFBF'),
        bottom=Side(style='thin', color='BFBFBF'),
    )
    align_center = Alignment(horizontal='center', vertical='center')
    align_left = Alignment(horizontal='left', vertical='center')

    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = thin_border
        cell.alignment = align_center
    ws.row_dimensions[1].height = 24

    sample_rows = [
        (1, 'Dr. Sunita Sharma', 'BDSS', 'Principal', '9812345678'),
        (2, 'Rajesh Kumar', 'BDSS', 'Invigilator', '9812345679'),
        (3, 'Manoj Verma', 'BDSS', 'Clerk', '9812345680'),
    ]
    for row_idx, row_vals in enumerate(sample_rows, 2):
        for col_idx, val in enumerate(row_vals, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.border = thin_border
            cell.alignment = align_center if col_idx in (1, 5) else align_left
            if col_idx == 5:
                cell.number_format = '@'

    widths = {1: 10, 2: 28, 3: 24, 4: 22, 5: 16}
    for col_idx, w in widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = w
    ws.freeze_panes = 'A2'

    ws_info = wb.create_sheet(title="Instructions")
    instructions = [
        ("CCS HAU Pre-Admission - External Staff Bulk Upload Guide", True),
        ("", False),
        ("1. Keep Row 1 headers intact on the 'External Staff' sheet: Sr. No. | Name | Department | Designation | Contact No.", False),
        ("2. Replace the 3 sample rows with actual staff provided by the external School / College.", False),
        ("3. Name and Department (School short name / Institution name, e.g., BDSS, CRPS, DAVPPS, GJSS, VBPS, OPJMS) are mandatory.", False),
        ("4. Enter 'Principal' (or 'Vice Principal' / 'Centre Supdt.') in Designation for the school head so you can filter and assign them as 'Centre Supdt.' in Staff Duties Master.", False),
        ("5. Contact No should be a 10-digit mobile number (optional).", False),
        ("6. Save as .xlsx and upload via Invigilator -> External Staff Master -> Select File -> IMPORT & SAVE after choosing the ET Type.", False),
        ("7. Re-uploading the same file is safe: duplicate records (same ET + Name + Department) are skipped automatically.", False),
    ]
    for r_idx, (line, is_bold) in enumerate(instructions, 1):
        c = ws_info.cell(row=r_idx, column=1, value=line)
        if is_bold:
            c.font = Font(bold=True, size=12, color='2D5A27')
    ws_info.column_dimensions['A'].width = 115

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _clean_import_text(val, max_len: int = 250) -> str:
    if val is None:
        return ''
    s = str(val).strip()
    # Neutralize accidental Excel formula prefix if present
    while s and s[0] in ('=', '+', '@'):
        s = s[1:].strip()
    return s[:max_len]


def _clean_import_phone(val) -> str:
    if val is None:
        return ''
    if isinstance(val, (int, float)):
        if val != val:  # NaN
            return ''
        s = str(int(round(val)))
    else:
        s = str(val).strip()
        if re.fullmatch(r'\d+\.0+', s):
            s = s.split('.')[0]
    s = re.sub(r'[^0-9+\-, /]', '', s).strip()
    return s[:50]


@invigilator_bp.route('/external-staff-master/sample-excel', methods=['GET'])
def external_staff_sample_excel():
    """Download exact .xlsx template for External Staff bulk upload."""
    data = _build_external_staff_sample_xlsx()
    return send_file(
        io.BytesIO(data),
        download_name='External_Staff_Sample.xlsx',
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


@invigilator_bp.route('/external-staff-master/import-excel', methods=['POST'])
def external_staff_import_excel():
    """Bulk import external school/college staff from .xlsx (or .csv) into PA_ExternalStaff_Trn."""
    et_id = request.form.get('et_id', type=int) or request.form.get('import_et_id', type=int)
    if not et_id:
        flash('Please select ET Type before importing Excel.', 'error')
        return redirect(url_for('invigilator.external_staff_master'))

    et_obj = PA_ET_Master.query.get(et_id)
    if not et_obj:
        flash('Invalid Entrance Test selected.', 'error')
        return redirect(url_for('invigilator.external_staff_master'))

    f = request.files.get('excel_file')
    if not f or not f.filename:
        flash('Please select an Excel (.xlsx) file to upload.', 'error')
        return redirect(url_for('invigilator.external_staff_master', search_et_id=et_id))

    ext = os.path.splitext(f.filename)[1].lower()
    if ext == '.xls':
        flash('Legacy .xls binary format is not supported. Please download "Sample Excel" (.xlsx) or save your file as .xlsx and upload again.', 'error')
        return redirect(url_for('invigilator.external_staff_master', search_et_id=et_id))

    safe_name, upload_err = validate_upload_file(f, {'.xlsx', '.csv'})
    if upload_err:
        flash(upload_err, 'error')
        return redirect(url_for('invigilator.external_staff_master', search_et_id=et_id))

    try:
        raw_bytes = f.read()
        raw_rows = []
        if ext == '.xlsx':
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
            ws = wb.worksheets[0]
            for r in ws.iter_rows(values_only=True):
                raw_rows.append(list(r))
            wb.close()
        else:
            text_data = raw_bytes.decode('utf-8-sig', errors='replace')
            for r in csv.reader(io.StringIO(text_data)):
                raw_rows.append(r)

        # Strip completely empty rows
        non_empty = [r for r in raw_rows if any(c is not None and str(c).strip() != '' for c in r)]
        if not non_empty:
            flash('Uploaded file is empty. Please fill staff rows using the Sample Excel format.', 'error')
            return redirect(url_for('invigilator.external_staff_master', search_et_id=et_id))

        # Detect header columns flexibly
        header_row = [str(c or '').strip().lower() for c in non_empty[0]]
        col_map = {}
        for idx, h in enumerate(header_row):
            h_norm = re.sub(r'[^a-z0-9]+', '', h)
            if h_norm in ('name', 'staffname', 'employeename', 'empname') and 'name' not in col_map:
                col_map['name'] = idx
            elif h_norm in ('department', 'dept', 'school', 'schoolname', 'college', 'institution', 'center', 'centre') and 'department' not in col_map:
                col_map['department'] = idx
            elif h_norm in ('designation', 'desig', 'post', 'role', 'duty') and 'designation' not in col_map:
                col_map['designation'] = idx
            elif h_norm in ('contactno', 'contact', 'mobile', 'mobileno', 'phone', 'phoneno') and 'contact' not in col_map:
                col_map['contact'] = idx

        has_header = 'name' in col_map
        data_rows = non_empty[1:] if has_header else non_empty
        if not has_header:
            # Positional fallback: 5+ columns (Sr, Name, Dept, Desig, Contact) or 4 columns (Name, Dept, Desig, Contact)
            if len(non_empty[0]) >= 5:
                col_map = {'name': 1, 'department': 2, 'designation': 3, 'contact': 4}
            else:
                col_map = {'name': 0, 'department': 1, 'designation': 2, 'contact': 3}

        # Existing records for this ET for duplicate prevention
        existing_rows = db.session.query(PA_ExternalStaff_Trn.name, PA_ExternalStaff_Trn.department).filter_by(fk_et_id=et_id).all()
        existing_keys = {
            ((n or '').strip().lower(), (d or '').strip().lower())
            for n, d in existing_rows
            if n
        }

        max_id = db.session.query(db.func.max(PA_ExternalStaff_Trn.id)).scalar() or 0
        inserted = 0
        dup_skipped = 0
        blank_skipped = 0

        def _get(row_vals, key):
            i = col_map.get(key)
            if i is None or i >= len(row_vals):
                return None
            return row_vals[i]

        for r in data_rows:
            name = _clean_import_text(_get(r, 'name'), 250)
            dept = _clean_import_text(_get(r, 'department'), 250)
            desig = _clean_import_text(_get(r, 'designation'), 250)
            contact = _clean_import_phone(_get(r, 'contact'))

            if not name:
                blank_skipped += 1
                continue
            key = (name.lower(), dept.lower())
            if key in existing_keys:
                dup_skipped += 1
                continue

            max_id += 1
            db.session.add(PA_ExternalStaff_Trn(
                id=max_id,
                fk_et_id=et_id,
                name=name,
                department=dept,
                designation=desig,
                contact_no=contact,
            ))
            existing_keys.add(key)
            inserted += 1

        db.session.commit()
        parts = [f"Imported {inserted} external staff record(s) for {et_obj.description}."]
        if dup_skipped:
            parts.append(f"{dup_skipped} duplicate(s) skipped.")
        if blank_skipped:
            parts.append(f"{blank_skipped} blank row(s) skipped.")
        flash(" ".join(parts), 'success' if inserted else 'warning')
    except Exception as e:
        db.session.rollback()
        flash(f'Error importing Excel file: {str(e)}', 'error')

    return redirect(url_for('invigilator.external_staff_master', search_et_id=et_id))


@invigilator_bp.route('/external-staff-master/bulk-delete', methods=['POST'])
def bulk_delete_external_staff():
    """Delete multiple selected External Staff records at once."""
    search_et_id = request.form.get('search_et_id', type=int)
    search_dept = (request.form.get('search_dept') or '').strip()
    ids = [int(x) for x in request.form.getlist('selected_staff_ids') if str(x).isdigit()]
    if not ids:
        flash('Please select at least one External Staff row to delete.', 'error')
        return redirect(url_for('invigilator.external_staff_master', search_et_id=search_et_id, search_dept=search_dept))
    try:
        deleted = PA_ExternalStaff_Trn.query.filter(PA_ExternalStaff_Trn.id.in_(ids)).delete(synchronize_session=False)
        db.session.commit()
        flash(f'Deleted {deleted} external staff record(s) successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Cannot delete selected records: {str(e)}', 'error')
    return redirect(url_for('invigilator.external_staff_master', search_et_id=search_et_id, search_dept=search_dept))


@invigilator_bp.route('/external-staff-master', methods=['GET', 'POST'])
def external_staff_master():
    edit_id = request.args.get('edit_id', type=int)
    edit_staff = PA_ExternalStaff_Trn.query.get(edit_id) if edit_id else None

    if request.method == 'POST':
        try:
            staff_id = request.form.get('staff_id')
            et_id = request.form.get('et_id')
            name = (request.form.get('name') or '').strip()
            department = (request.form.get('department') or '').strip()
            designation = (request.form.get('designation') or '').strip()
            contact_no = (request.form.get('contact_no') or '').strip()
            ret_et_id = request.form.get('search_et_id', type=int) or (int(et_id) if et_id and str(et_id).isdigit() else None)
            ret_dept = (request.form.get('search_dept') or '').strip()

            if not et_id or not name:
                flash('Entrance Test and Name are mandatory.', 'error')
                return redirect(url_for('invigilator.external_staff_master', search_et_id=ret_et_id, search_dept=ret_dept))

            # Validate ET exists
            if not PA_ET_Master.query.get(et_id):
                flash('Invalid Entrance Test selected.', 'error')
                return redirect(url_for('invigilator.external_staff_master'))

            if staff_id:
                staff = PA_ExternalStaff_Trn.query.get(staff_id)
                if staff:
                    staff.fk_et_id = et_id
                    staff.name = name
                    staff.department = department
                    staff.designation = designation
                    staff.contact_no = contact_no
                    flash('External Staff updated successfully!', 'success')
            else:
                max_id = db.session.query(db.func.max(PA_ExternalStaff_Trn.id)).scalar() or 0
                new_staff = PA_ExternalStaff_Trn(
                    id=max_id + 1,
                    fk_et_id=et_id,
                    name=name,
                    department=department,
                    designation=designation,
                    contact_no=contact_no
                )
                db.session.add(new_staff)
                flash('External Staff saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.external_staff_master', search_et_id=ret_et_id, search_dept=ret_dept))
        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    # Fetch current session to filter ETs
    active_session = AcademicSession.query.filter_by(is_active=True).first()
    if active_session:
        ets = PA_ET_Master.query.filter_by(fk_session_id=active_session.id).order_by(PA_ET_Master.dated.desc()).all()
    else:
        sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).limit(2).all()
        session_ids = [s.id for s in sessions]
        ets = PA_ET_Master.query.filter(PA_ET_Master.fk_session_id.in_(session_ids)).order_by(PA_ET_Master.dated.desc()).all()

    # Handle search filters
    search_et_id = request.args.get('search_et_id', type=int)
    search_dept = (request.args.get('search_dept') or '').strip()
    search_q = (request.args.get('search_q') or '').strip()

    dept_q = db.session.query(PA_ExternalStaff_Trn.department).filter(
        PA_ExternalStaff_Trn.department != None,
        PA_ExternalStaff_Trn.department != ''
    )
    if search_et_id:
        dept_q = dept_q.filter(PA_ExternalStaff_Trn.fk_et_id == search_et_id)
    departments = [d[0] for d in dept_q.distinct().order_by(PA_ExternalStaff_Trn.department.asc()).all() if d[0]]

    query = PA_ExternalStaff_Trn.query
    if search_et_id:
        query = query.filter_by(fk_et_id=search_et_id)
    else:
        query = query.filter(PA_ExternalStaff_Trn.name != None)
    if search_dept:
        query = query.filter(PA_ExternalStaff_Trn.department == search_dept)
    if search_q:
        like_pat = f"%{search_q}%"
        query = query.filter(
            db.or_(
                PA_ExternalStaff_Trn.name.like(like_pat),
                PA_ExternalStaff_Trn.designation.like(like_pat),
                PA_ExternalStaff_Trn.department.like(like_pat),
                PA_ExternalStaff_Trn.contact_no.like(like_pat),
            )
        )

    page = request.args.get('page', 1, type=int)
    pagination = query.order_by(PA_ExternalStaff_Trn.department.asc(), PA_ExternalStaff_Trn.name.asc()).paginate(page=page, per_page=15, error_out=False)
    staff_list = pagination.items

    return render_template('invigilator/external_staff_master.html',
                           ets=ets,
                           staff_list=staff_list,
                           edit_staff=edit_staff,
                           pagination=pagination,
                           search_et_id=search_et_id,
                           search_dept=search_dept,
                           search_q=search_q,
                           departments=departments)

@invigilator_bp.route('/delete-external-staff/<int:id>')
def delete_external_staff(id):
    search_et_id = request.args.get('search_et_id')
    search_dept = request.args.get('search_dept', '')
    try:
        staff = PA_ExternalStaff_Trn.query.get_or_404(id)
        db.session.delete(staff)
        db.session.commit()
        flash('External Staff deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this External Staff.', 'error')
    return redirect(url_for('invigilator.external_staff_master', search_et_id=search_et_id, search_dept=search_dept))

@invigilator_bp.route('/api/erp-employees', methods=['GET'])
def api_erp_employees():
    """Live HAU ERP (`SAL_Employee_Mst`) search for Invigilator Staff Allocation & Exemption."""
    et_id = request.args.get('et_id', type=int)
    exclude_ex = request.args.get('exclude_exempted', '0') in ('1', 'true', 'yes')
    limit = request.args.get('limit', 150, type=int)
    filters = {
        'emp_code': request.args.get('emp_code', ''),
        'emp_name': request.args.get('emp_name', ''),
        'dept_id': request.args.get('dept_id', ''),
        'desig_id': request.args.get('desig_id', ''),
        'loc_id': request.args.get('loc_id', ''),
        'city_id': request.args.get('city_id', ''),
        'nature_id': request.args.get('nature_id', ''),
        'controlling_id': request.args.get('controlling_id', ''),
        'grade_id': request.args.get('grade_id', ''),
        'grade_pay': request.args.get('grade_pay', ''),
        'gender': request.args.get('gender', ''),
    }
    rows = search_erp_employees(filters, et_id=et_id, exclude_exempted=exclude_ex, limit=limit)
    return jsonify({'success': True, 'count': len(rows), 'employees': rows})


@invigilator_bp.route('/api/center-rooms/<int:center_id>', methods=['GET'])
def api_center_rooms(center_id):
    rooms = PA_Exam_Center_Trn.query.filter_by(fk_exam_center_id=center_id).order_by(PA_Exam_Center_Trn.order_by.asc(), PA_Exam_Center_Trn.id.asc()).all()
    return jsonify({'success': True, 'rooms': [{'id': r.id, 'name': r.room_no, 'capacity': r.room_capacity} for r in rooms]})


@invigilator_bp.route('/api/et-centers/<int:et_id>', methods=['GET'])
def api_et_centers(et_id):
    """Return Exam Centers and ET Date for a given Entrance Test."""
    et = PA_ET_Master.query.get(et_id)
    centers = PA_Exam_Center_Mst.query.filter_by(fk_et_id=et_id).order_by(
        db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
        PA_Exam_Center_Mst.order_by.asc(),
        PA_Exam_Center_Mst.name.asc(),
    ).all()
    return jsonify({
        'success': True,
        'et_date': et.dated.strftime('%d/%m/%Y') if et and et.dated else '',
        'centers': [{'id': c.id, 'name': c.name, 'code': c.code or ''} for c in centers],
    })


@invigilator_bp.route('/api/category-remuneration', methods=['GET'])
def api_category_remuneration():
    """Return configured Remuneration Type, Rate, and From/To dates for an ET + Staff Category."""
    et_id = request.args.get('et_id', type=int)
    staff_cat_id = request.args.get('staff_cat_id', type=int)
    if not staff_cat_id:
        return jsonify({'success': True, 'found': False})

    row = None
    if et_id:
        row = db.session.execute(
            text("""
                SELECT TOP 1 Remuneration, Amount, FromDate, ToDate
                FROM PA_Cat_Remuneration_Configuration
                WHERE Fk_ETID = :et_id AND Pk_StaffCatID = :cat_id
                ORDER BY Pk_Id DESC
            """),
            {'et_id': et_id, 'cat_id': staff_cat_id},
        ).fetchone()
    if not row:
        row = db.session.execute(
            text("""
                SELECT TOP 1 Remuneration, Amount, FromDate, ToDate
                FROM PA_Cat_Remuneration_Configuration
                WHERE Pk_StaffCatID = :cat_id
                ORDER BY Pk_Id DESC
            """),
            {'cat_id': staff_cat_id},
        ).fetchone()

    if not row:
        return jsonify({'success': True, 'found': False})

    rem_type = (row[0] or '').strip()
    rate = float(row[1] or 0)
    from_d = row[2].strftime('%d/%m/%Y') if row[2] else ''
    to_d = row[3].strftime('%d/%m/%Y') if row[3] else ''
    return jsonify({
        'success': True,
        'found': True,
        'remuneration_type': rem_type,
        'rate': rate,
        'from_date': from_d,
        'to_date': to_d,
    })


@invigilator_bp.route('/api/external-staff', methods=['GET'])
def api_external_staff():
    """Searchable External School / College Staff list for an Entrance Test with current duty badges."""
    et_id = request.args.get('et_id', type=int)
    department = (request.args.get('department') or '').strip()
    q = (request.args.get('q') or '').strip()
    limit = max(1, min(request.args.get('limit', 150, type=int) or 150, 500))

    if not et_id:
        return jsonify({'success': True, 'count': 0, 'departments': [], 'staff': []})

    dept_rows = db.session.query(PA_ExternalStaff_Trn.department).filter(
        PA_ExternalStaff_Trn.fk_et_id == et_id,
        PA_ExternalStaff_Trn.department != None,
        PA_ExternalStaff_Trn.department != '',
    ).distinct().order_by(PA_ExternalStaff_Trn.department.asc()).all()
    departments = [d[0] for d in dept_rows if d[0]]

    query = PA_ExternalStaff_Trn.query.filter_by(fk_et_id=et_id)
    if department:
        query = query.filter(PA_ExternalStaff_Trn.department == department)
    if q:
        pat = f"%{q}%"
        query = query.filter(
            db.or_(
                PA_ExternalStaff_Trn.name.like(pat),
                PA_ExternalStaff_Trn.designation.like(pat),
                PA_ExternalStaff_Trn.department.like(pat),
                PA_ExternalStaff_Trn.contact_no.like(pat),
            )
        )
    rows = query.order_by(PA_ExternalStaff_Trn.department.asc(), PA_ExternalStaff_Trn.name.asc()).limit(limit).all()

    assigned_map = {}
    try:
        as_rows = db.session.execute(
            text("""
                SELECT t.FK_ExStaffId, c.Name AS center_name, sc.Description AS cat_name
                FROM PA_StaffDuties_Trn t
                LEFT JOIN PA_Exam_Center_Mst c ON t.fk_examCenterId = c.pk_examCenterId
                LEFT JOIN StaffCategory_Mst sc ON t.Fk_StaffCatID = sc.Pk_StaffCatID
                WHERE t.Fk_ETID = :et_id AND t.FK_ExStaffId IS NOT NULL
            """),
            {'et_id': et_id},
        ).fetchall()
        for ar in as_rows:
            assigned_map[int(ar[0])] = f"{ar[2] or 'Assigned'} @ {ar[1] or ''}".strip(' @')
    except Exception:
        pass

    staff_list = [{
        'id': r.id,
        'name': (r.name or '').strip(),
        'department': (r.department or '').strip(),
        'designation': (r.designation or '').strip(),
        'contact_no': (r.contact_no or '').strip(),
        'assigned_info': assigned_map.get(r.id, ''),
    } for r in rows]

    return jsonify({'success': True, 'count': len(staff_list), 'departments': departments, 'staff': staff_list})


@invigilator_bp.route('/api/external-staff/quick-add', methods=['POST'])
def api_external_staff_quick_add():
    """Quickly add an external school Principal/staff member directly from Duty Allocation or Duty Letters."""
    data = request.get_json(silent=True) or request.form
    et_id = int(data.get('et_id')) if str(data.get('et_id') or '').isdigit() else None
    name = _clean_import_text(data.get('name'), 250)
    department = _clean_import_text(data.get('department'), 250)
    designation = _clean_import_text(data.get('designation'), 250)
    contact_no = _clean_import_phone(data.get('contact_no'))

    if not et_id or not name or not department:
        return jsonify({'success': False, 'error': 'Entrance Test, Staff Name, and School/Department are required.'}), 400
    if not PA_ET_Master.query.get(et_id):
        return jsonify({'success': False, 'error': 'Invalid Entrance Test selected.'}), 400

    existing = PA_ExternalStaff_Trn.query.filter(
        PA_ExternalStaff_Trn.fk_et_id == et_id,
        db.func.lower(PA_ExternalStaff_Trn.name) == name.lower(),
        db.func.lower(PA_ExternalStaff_Trn.department) == department.lower(),
    ).first()
    if existing:
        return jsonify({
            'success': True,
            'created': False,
            'message': 'Existing external staff record found and selected.',
            'staff': {
                'id': existing.id,
                'name': existing.name,
                'department': existing.department,
                'designation': existing.designation or '',
                'contact_no': existing.contact_no or '',
            },
        })

    try:
        max_id = db.session.query(db.func.max(PA_ExternalStaff_Trn.id)).scalar() or 0
        rec = PA_ExternalStaff_Trn(
            id=max_id + 1,
            fk_et_id=et_id,
            name=name,
            department=department,
            designation=designation,
            contact_no=contact_no,
        )
        db.session.add(rec)
        db.session.commit()
        return jsonify({
            'success': True,
            'created': True,
            'message': 'External staff added and selected.',
            'staff': {
                'id': rec.id,
                'name': rec.name,
                'department': rec.department,
                'designation': rec.designation or '',
                'contact_no': rec.contact_no or '',
            },
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(e)}), 500


@invigilator_bp.route('/exemption-et-duties', methods=['GET', 'POST'])
def exemption_et_duties():
    edit_id = request.args.get('edit_id', type=int)
    edit_exemption = PA_Exemption_Mst.query.get(edit_id) if edit_id else None
    erp_masters = get_erp_filter_masters()

    if request.method == 'POST':
        post_action = request.form.get('action', 'manual')
        try:
            session_id = request.form.get('session_id', type=int)
            et_id = request.form.get('et_id', type=int)

            if not session_id or not et_id:
                flash('Please select Academic Session and Entrance Test first.', 'error')
                return redirect(url_for('invigilator.exemption_et_duties'))
            if not AcademicSession.query.get(session_id) or not PA_ET_Master.query.get(et_id):
                flash('Invalid Academic Session or Entrance Test selected.', 'error')
                return redirect(url_for('invigilator.exemption_et_duties'))

            if post_action == 'bulk_exempt':
                selected_payloads = request.form.getlist('erp_emp_payload')
                if not selected_payloads:
                    flash('Please select at least one HAU ERP employee to exempt.', 'error')
                    return redirect(url_for('invigilator.exemption_et_duties', session_id=session_id, et_id=et_id))

                existing_emp_ids = {
                    str(r[0]).strip()
                    for r in db.session.execute(
                        text("SELECT Emp_Id FROM PA_Exemption_Detail WHERE FK_ETID = :et_id AND Emp_Id IS NOT NULL"),
                        {'et_id': et_id}
                    ).fetchall()
                    if r[0]
                }
                mst = PA_Exemption_Mst.query.filter_by(fk_session_id=session_id, fk_et_id=et_id).first()
                if not mst:
                    max_mst_id = db.session.query(db.func.max(PA_Exemption_Mst.id)).scalar() or 0
                    mst = PA_Exemption_Mst(id=max_mst_id + 1, fk_session_id=session_id, fk_et_id=et_id)
                    db.session.add(mst)
                    db.session.flush()

                added = 0
                skipped = 0
                max_dtl_id = db.session.query(db.func.max(PA_Exemption_Detail.id)).scalar() or 0
                for raw in selected_payloads:
                    try:
                        emp = json.loads(raw)
                    except Exception:
                        continue
                    eid = str(emp.get('emp_id') or '').strip()
                    if eid and eid in existing_emp_ids:
                        skipped += 1
                        continue
                    max_dtl_id += 1
                    db.session.add(PA_Exemption_Detail(
                        id=max_dtl_id,
                        fk_exemption_id=mst.id,
                        emp_id=eid or None,
                        staff_name=(emp.get('staff_name') or '')[:250],
                        department=(emp.get('department') or '')[:250],
                        designation=(emp.get('designation') or '')[:250],
                        contact_no=(emp.get('contact_no') or '')[:15],
                        fk_et_id=et_id,
                    ))
                    if eid:
                        existing_emp_ids.add(eid)
                    added += 1

                db.session.commit()
                msg = f"Exempted {added} employee(s) from Entrance Test duty."
                if skipped:
                    msg += f" ({skipped} already exempted, skipped.)"
                flash(msg, 'success' if added else 'warning')
                return redirect(url_for('invigilator.exemption_et_duties', session_id=session_id, et_id=et_id))

            # Single / Manual entry or Edit
            exemp_mst_id = request.form.get('exemp_mst_id')
            emp_id = (request.form.get('emp_id') or '').strip()
            staff_name = (request.form.get('staff_name') or '').strip()
            department = (request.form.get('department') or '').strip()
            designation = (request.form.get('designation') or '').strip()
            contact_no = (request.form.get('contact_no') or '').strip()

            if not staff_name:
                flash('Staff Name is mandatory.', 'error')
                return redirect(url_for('invigilator.exemption_et_duties', session_id=session_id, et_id=et_id))

            if exemp_mst_id:
                mst = PA_Exemption_Mst.query.get(exemp_mst_id)
                if mst:
                    mst.fk_session_id = session_id
                    mst.fk_et_id = et_id
                    if mst.details:
                        dtl = mst.details[0]
                        dtl.emp_id = emp_id
                        dtl.staff_name = staff_name
                        dtl.department = department
                        dtl.designation = designation
                        dtl.contact_no = contact_no
                        dtl.fk_et_id = et_id
                    flash('Exemption updated successfully!', 'success')
            else:
                mst = PA_Exemption_Mst.query.filter_by(fk_session_id=session_id, fk_et_id=et_id).first()
                if not mst:
                    max_mst_id = db.session.query(db.func.max(PA_Exemption_Mst.id)).scalar() or 0
                    mst = PA_Exemption_Mst(id=max_mst_id + 1, fk_session_id=session_id, fk_et_id=et_id)
                    db.session.add(mst)
                    db.session.flush()
                max_dtl_id = db.session.query(db.func.max(PA_Exemption_Detail.id)).scalar() or 0
                db.session.add(PA_Exemption_Detail(
                    id=max_dtl_id + 1,
                    fk_exemption_id=mst.id,
                    emp_id=emp_id or None,
                    staff_name=staff_name,
                    department=department,
                    designation=designation,
                    contact_no=contact_no,
                    fk_et_id=et_id
                ))
                flash('Exemption saved successfully!', 'success')

            db.session.commit()
            return redirect(url_for('invigilator.exemption_et_duties', session_id=session_id, et_id=et_id))

        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    selected_session_id = request.args.get('session_id', type=int) or (edit_exemption.fk_session_id if edit_exemption else None)
    selected_et_id = request.args.get('et_id', type=int) or (edit_exemption.fk_et_id if edit_exemption else None)
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).all()
    ets = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()

    page = request.args.get('page', 1, type=int)
    dtl_q = PA_Exemption_Detail.query.options(
        joinedload(PA_Exemption_Detail.exemption).joinedload(PA_Exemption_Mst.et_master)
    )
    if selected_et_id:
        dtl_q = dtl_q.filter_by(fk_et_id=selected_et_id)
    pagination = dtl_q.order_by(PA_Exemption_Detail.id.desc()).paginate(page=page, per_page=15, error_out=False)
    exemption_details = pagination.items

    return render_template('invigilator/exemption_et_duties.html',
                           sessions=sessions,
                           ets=ets,
                           exemption_details=exemption_details,
                           edit_exemption=edit_exemption,
                           pagination=pagination,
                           erp_masters=erp_masters,
                           selected_session_id=selected_session_id,
                           selected_et_id=selected_et_id)

@invigilator_bp.route('/delete-exemption/<int:id>')
def delete_exemption(id):
    try:
        dtl = PA_Exemption_Detail.query.get(id)
        if dtl:
            db.session.delete(dtl)
        else:
            exemp = PA_Exemption_Mst.query.get_or_404(id)
            db.session.delete(exemp)
        db.session.commit()
        flash('Exemption deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Cannot delete this exemption.', 'error')
    return redirect(url_for('invigilator.exemption_et_duties'))

@invigilator_bp.route('/staff-duties-master', methods=['GET', 'POST'])
def staff_duties_master():
    from app.models import UM_Users_Mst, PA_StaffDuties_Room_Details
    
    action = request.args.get('action')
    edit_et_id = request.args.get('edit_et_id', type=int) or request.form.get('edit_et_id', type=int)
    edit_id = request.args.get('edit_id', type=int) or request.form.get('edit_id', type=int)
    search_session_id = request.args.get('search_session_id', type=int) or request.form.get('session_id', type=int)
    search_et_id = request.args.get('search_et_id', type=int) or request.form.get('et_id', type=int)
    
    # If we are editing an ET, we inherently want to search for that ET's data
    if edit_et_id and not search_et_id:
        search_et_id = edit_et_id

    show_form = action in ['add_new', 'search'] or edit_et_id or edit_id or request.method == 'POST' or search_et_id or search_session_id
    
    sessions = AcademicSession.query.order_by(AcademicSession.session_order.desc()).all()
    ets_all = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()

    if not show_form:
        active_session = AcademicSession.query.filter_by(is_active=True).first()
        query = PA_ET_Master.query
        if active_session:
            query = query.filter_by(fk_session_id=active_session.id)
        page = request.args.get('page', 1, type=int)
        pagination = query.order_by(PA_ET_Master.dated.desc()).paginate(page=page, per_page=10, error_out=False)
        return render_template('invigilator/staff_duty_first_look.html', ets=pagination.items, pagination=pagination)

    edit_duty_trn = PA_StaffDuties_Trn.query.get(edit_id) if edit_id else None

    edit_from_date = ''
    edit_to_date = ''
    if edit_duty_trn:
        from datetime import datetime
        try:
            if edit_duty_trn.from_date:
                # Try parsing standard formats that might be in DB
                for fmt in ('%d/%b/%Y', '%Y-%m-%d', '%d/%m/%Y', '%d-%b-%Y'):
                    try:
                        edit_from_date = datetime.strptime(edit_duty_trn.from_date, fmt).strftime('%d/%m/%Y')
                        break
                    except ValueError:
                        pass
        except Exception:
            pass
            
        try:
            if edit_duty_trn.to_date:
                for fmt in ('%d/%b/%Y', '%Y-%m-%d', '%d/%m/%Y', '%d-%b-%Y'):
                    try:
                        edit_to_date = datetime.strptime(edit_duty_trn.to_date, fmt).strftime('%d/%m/%Y')
                        break
                    except ValueError:
                        pass
        except Exception:
            pass

    
    # Internal Employee Search directly from HAU ERP (`SAL_Employee_Mst`)
    erp_masters = get_erp_filter_masters()
    search_emp_code = request.args.get('search_emp_code', '').strip()
    search_emp_name = request.args.get('search_emp_name', '').strip()
    employees = []
    if search_emp_code or search_emp_name:
        employees = search_erp_employees(
            {'emp_code': search_emp_code, 'emp_name': search_emp_name},
            et_id=search_et_id,
            exclude_exempted=False,
            limit=50,
        )

    if request.method == 'POST':
        if request.form.get('action') == 'save':
            try:
                session_id = request.form.get('session_id')
                et_id = request.form.get('et_id')
                exam_center_id = request.form.get('exam_center_id')
                room_ids = request.form.getlist('room_ids')
                
                staff_type_id = request.form.get('staff_type_id')
                staff_cat_id = request.form.get('staff_cat_id')
                staff_mode = request.form.get('staff_mode')
                
                emp_id = (request.form.get('emp_id') or '').strip()
                emp_code = (request.form.get('emp_code') or '').strip()
                ex_staff_id = request.form.get('ex_staff_id')
                staff_name = (request.form.get('staff_name') or '').strip()
                designation = (request.form.get('designation') or '').strip()
                department = (request.form.get('department') or '').strip()
                contact_no = (request.form.get('contact_no') or '').strip()
                
                rem_type = request.form.get('rem_type')
                rate = request.form.get('rate', type=float) or 0
                from_date = request.form.get('from_date')
                to_date = request.form.get('to_date')
                amount = request.form.get('amount', type=float) or 0

                if not session_id or not et_id or not staff_name or not exam_center_id:
                    flash('Please fill all mandatory fields.', 'error')
                else:
                    # Block allocating an exempted internal employee for this ET
                    if staff_mode == '0' and emp_id:
                        is_ex = db.session.execute(
                            text("SELECT TOP 1 1 FROM PA_Exemption_Detail WHERE FK_ETID = :et_id AND Emp_Id = :eid"),
                            {'et_id': int(et_id), 'eid': emp_id},
                        ).fetchone()
                        if is_ex:
                            flash(f'{staff_name} ({emp_code or emp_id}) is EXEMPTED from this Entrance Test duty and cannot be assigned.', 'error')
                            return redirect(url_for('invigilator.staff_duties_master', edit_et_id=et_id))

                    mst = PA_StaffDuties_Mst.query.filter_by(fk_session_id=session_id, fk_et_id=et_id).first()
                    if not mst:
                        max_mst_id = db.session.query(db.func.max(PA_StaffDuties_Mst.id)).scalar() or 0
                        mst = PA_StaffDuties_Mst(id=max_mst_id + 1, fk_session_id=session_id, fk_et_id=et_id)
                        db.session.add(mst)
                        db.session.flush()

                    if edit_duty_trn:
                        dtl = edit_duty_trn
                        dtl.staff_name = staff_name
                        dtl.department = department
                        dtl.designation = designation
                        dtl.contact_no = contact_no
                        dtl.staff_type_desc = 'Internal' if staff_mode == '0' else 'External'
                        dtl.fk_exam_center_id = exam_center_id
                        dtl.fk_staff_type_id = staff_type_id if staff_type_id else None
                        dtl.fk_staff_cat_id = staff_cat_id if staff_cat_id else None
                        dtl.emp_id = emp_id if staff_mode == '0' else None
                        dtl.emp_code = emp_code if staff_mode == '0' else None
                        dtl.fk_ex_staff_id = ex_staff_id if staff_mode == '1' else None
                        dtl.remuneration_type = rem_type
                        dtl.rate = rate
                        dtl.from_date = from_date
                        dtl.to_date = to_date
                        dtl.amount = amount
                        
                        PA_StaffDuties_Room_Details.query.filter_by(fk_trn_id=dtl.id).delete()
                        flash('Staff Duty updated successfully!', 'success')
                    else:
                        max_dtl_id = db.session.query(db.func.max(PA_StaffDuties_Trn.id)).scalar() or 0
                        dtl = PA_StaffDuties_Trn(
                            id=max_dtl_id + 1,
                            fk_staff_id=mst.id,
                            staff_name=staff_name,
                            department=department,
                            designation=designation,
                            contact_no=contact_no,
                            staff_type_desc='Internal' if staff_mode == '0' else 'External',
                            fk_exam_center_id=exam_center_id,
                            fk_staff_type_id=staff_type_id if staff_type_id else None,
                            fk_staff_cat_id=staff_cat_id if staff_cat_id else None,
                            fk_et_id=et_id,
                            emp_id=emp_id if staff_mode == '0' else None,
                            emp_code=emp_code if staff_mode == '0' else None,
                            fk_ex_staff_id=ex_staff_id if staff_mode == '1' else None,
                            remuneration_type=rem_type,
                            rate=rate,
                            from_date=from_date,
                            to_date=to_date,
                            amount=amount
                        )
                        db.session.add(dtl)
                        db.session.flush()
                        flash('Staff Duty assigned successfully!', 'success')

                    room_no_str_list = []
                    for rid in room_ids:
                        room_obj = PA_Exam_Center_Trn.query.get(rid)
                        if room_obj:
                            room_no_str_list.append(room_obj.room_no)
                            max_rd_id = db.session.query(db.func.max(PA_StaffDuties_Room_Details.id)).scalar() or 0
                            rd = PA_StaffDuties_Room_Details(
                                id=max_rd_id + 1,
                                fk_room_id=rid,
                                room_no=room_obj.room_no,
                                fk_et_id=et_id,
                                fk_staff_id_mst=mst.id,
                                fk_trn_id=dtl.id,
                                emp_id=dtl.emp_id,
                                fk_ex_staff_id=dtl.fk_ex_staff_id
                            )
                            db.session.add(rd)
                    
                    dtl.room_no = ", ".join(room_no_str_list)
                    db.session.commit()
                    return redirect(url_for('invigilator.staff_duties_master', edit_et_id=et_id))
                
            except Exception as e:
                db.session.rollback()
                flash(f'An error occurred: {str(e)}', 'error')

        # If it's a POST but action != 'save', we just want to load the template down below (postback)
        if request.form.get('action') == 'search':
            pass  # Handled below by checking request.form directly

    search_session_id = request.args.get('search_session_id', type=int) or request.form.get('session_id', type=int)
    search_et_id = request.args.get('search_et_id', type=int) or request.form.get('et_id', type=int) or edit_et_id

    if search_et_id and not search_session_id:
        et_obj = PA_ET_Master.query.get(search_et_id)
        if et_obj:
            search_session_id = et_obj.fk_session_id

    if not search_session_id and not search_et_id:
        active_session = AcademicSession.query.filter_by(is_active=True).first()
        if active_session:
            search_session_id = active_session.id

    if search_session_id and not search_et_id:
        # User requested: "initially it is the complete for a session ok"
        pass

    if search_session_id:
        sessions = [AcademicSession.query.get(search_session_id)]
    else:
        sessions = AcademicSession.query.order_by(AcademicSession.session_order.desc()).all()

    et_query = PA_ET_Master.query
    if search_session_id:
        et_query = et_query.filter_by(fk_session_id=search_session_id)
    ets = et_query.order_by(PA_ET_Master.dated.desc()).all()

    center_query = PA_Exam_Center_Mst.query
    if search_session_id:
        center_query = center_query.filter_by(fk_session_id=search_session_id)
    if search_et_id:
        center_query = center_query.filter_by(fk_et_id=search_et_id)
    centers = center_query.order_by(PA_Exam_Center_Mst.name.asc()).all()

    staff_types = StaffType_Mst.query.order_by(StaffType_Mst.description.asc()).all()
    categories = StaffCategory_Mst.query.order_by(StaffCategory_Mst.description.asc()).all()

    external_staff_list = []
    external_departments = []
    if search_et_id:
        external_staff_list = PA_ExternalStaff_Trn.query.filter_by(fk_et_id=search_et_id).order_by(PA_ExternalStaff_Trn.name).limit(200).all()
        ext_dept_rows = db.session.query(PA_ExternalStaff_Trn.department).filter(
            PA_ExternalStaff_Trn.fk_et_id == search_et_id,
            PA_ExternalStaff_Trn.department != None,
            PA_ExternalStaff_Trn.department != '',
        ).distinct().order_by(PA_ExternalStaff_Trn.department.asc()).all()
        external_departments = [d[0] for d in ext_dept_rows if d[0]]

    rooms_data = []
    selected_rooms = []
    if edit_duty_trn:
        selected_rooms = [str(r.fk_room_id) for r in edit_duty_trn.assigned_rooms]

    active_center_id = request.form.get('exam_center_id', type=int)
    if not active_center_id and edit_duty_trn:
        active_center_id = edit_duty_trn.fk_exam_center_id
        
    if active_center_id:
        center_for_rooms = PA_Exam_Center_Mst.query.get(active_center_id)
        if center_for_rooms:
            for r in center_for_rooms.rooms:
                rooms_data.append({'id': r.id, 'name': r.room_no, 'center_id': center_for_rooms.id, 'center_name': center_for_rooms.name})

    # Grid Filters
    grid_filter_center = request.args.get('grid_filter_center', type=int)
    grid_filter_dept = request.args.get('grid_filter_dept')
    grid_filter_name = request.args.get('grid_filter_name')
    grid_filter_staff_type = request.args.get('grid_filter_staff_type', type=int)

    # Department list for filter dropdown
    unique_depts = db.session.query(PA_StaffDuties_Trn.department).filter(PA_StaffDuties_Trn.department != None).distinct().order_by(PA_StaffDuties_Trn.department.asc()).all()
    departments = [d[0] for d in unique_depts]

    trn_query = PA_StaffDuties_Trn.query.join(PA_StaffDuties_Mst).outerjoin(PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id).outerjoin(StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id)
    
    if search_session_id:
        trn_query = trn_query.filter(PA_StaffDuties_Mst.fk_session_id == search_session_id)

    if search_et_id:
        trn_query = trn_query.filter(PA_StaffDuties_Mst.fk_et_id == search_et_id)
        
    # Apply Grid Filters
    if grid_filter_center:
        trn_query = trn_query.filter(PA_StaffDuties_Trn.fk_exam_center_id == grid_filter_center)
    if grid_filter_dept:
        trn_query = trn_query.filter(PA_StaffDuties_Trn.department == grid_filter_dept)
    if grid_filter_name:
        trn_query = trn_query.filter(PA_StaffDuties_Trn.staff_name.like(f'%{grid_filter_name}%'))
    if grid_filter_staff_type:
        trn_query = trn_query.filter(PA_StaffDuties_Trn.fk_staff_type_id == grid_filter_staff_type)

    # Apply sorting: Exam Center Order -> Staff Category Order -> Rate -> Staff Duty ID
    page = request.args.get('page', 1, type=int)
    pagination = trn_query.order_by(
        PA_Exam_Center_Mst.order_by.asc(), 
        StaffCategory_Mst.category_order.asc(), 
        PA_StaffDuties_Trn.rate.desc(),
        PA_StaffDuties_Trn.id.asc()
    ).paginate(page=page, per_page=10, error_out=False)
    allocated_staff = pagination.items

    return render_template('invigilator/staff_duty_allocation.html',
                           sessions=sessions,
                           ets=ets,
                           centers=centers,
                           rooms_data=rooms_data,
                           selected_rooms=selected_rooms,
                           staff_types=staff_types,
                           categories=categories,
                           allocated_staff=allocated_staff,
                           pagination=pagination,
                           search_session_id=search_session_id,
                           search_et_id=search_et_id,
                           edit_duty=edit_duty_trn,
                           edit_from_date=edit_from_date,
                           edit_to_date=edit_to_date,
                           employees=employees,
                           erp_masters=erp_masters,
                           external_staff_list=external_staff_list,
                           external_departments=external_departments,
                           departments=departments,
                           grid_filter_center=grid_filter_center,
                           grid_filter_dept=grid_filter_dept,
                           grid_filter_name=grid_filter_name,
                           grid_filter_staff_type=grid_filter_staff_type)

@invigilator_bp.route('/delete-duty/<int:id>')
def delete_duty(id):
    from app.models import PA_StaffDuties_Room_Details
    et_id = request.args.get('search_et_id', type=int)
    session_id = request.args.get('search_session_id', type=int)
    try:
        dtl = PA_StaffDuties_Trn.query.get_or_404(id)
        et_id = et_id or dtl.fk_et_id
        PA_StaffDuties_Room_Details.query.filter_by(fk_trn_id=dtl.id).delete()
        try:
            db.session.execute(text("DELETE FROM PA_Portal_DutyLetter_Dispatch WHERE Fk_TrnID = :tid"), {'tid': dtl.id})
        except Exception:
            pass
        db.session.delete(dtl)
        db.session.commit()
        flash('Staff duty assignment deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Cannot delete this assignment: {e}', 'error')
    return redirect(url_for('invigilator.staff_duties_master', edit_et_id=et_id, search_session_id=session_id))

@invigilator_bp.route('/swap-duties', methods=['GET', 'POST'])
def swap_duties():
    search_session_id = request.values.get('search_session_id', type=int)
    search_et_id = request.values.get('search_et_id', type=int)

    if request.method == 'POST':
        try:
            duty1_id = request.form.get('duty1_id', type=int)
            duty2_id = request.form.get('duty2_id', type=int)

            if not duty1_id or not duty2_id:
                flash('Please select two duties to swap.', 'error')
                return redirect(url_for('invigilator.swap_duties', search_session_id=search_session_id, search_et_id=search_et_id))

            if duty1_id == duty2_id:
                flash('Cannot swap a duty with itself.', 'error')
                return redirect(url_for('invigilator.swap_duties', search_session_id=search_session_id, search_et_id=search_et_id))

            dtl1 = PA_StaffDuties_Trn.query.get(duty1_id)
            dtl2 = PA_StaffDuties_Trn.query.get(duty2_id)

            if not dtl1 or not dtl2:
                flash('One or both selected duties do not exist or are invalid.', 'error')
                return redirect(url_for('invigilator.swap_duties', search_session_id=search_session_id, search_et_id=search_et_id))

            # Swap ALL staff identity fields cleanly so Portal Dispatch & reports remain accurate
            for attr in ('staff_name', 'department', 'designation', 'contact_no', 'emp_id', 'emp_code', 'fk_ex_staff_id', 'staff_type_desc'):
                v1, v2 = getattr(dtl1, attr), getattr(dtl2, attr)
                setattr(dtl1, attr, v2)
                setattr(dtl2, attr, v1)

            db.session.commit()
            flash('Duties swapped successfully!', 'success')
            return redirect(url_for('invigilator.swap_duties', search_session_id=search_session_id, search_et_id=search_et_id or dtl1.fk_et_id))

        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {str(e)}', 'error')

    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).all()
    ets = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()

    filter_center = request.args.get('filter_center', type=int)
    filter_dept = (request.args.get('filter_dept') or '').strip()
    filter_name = (request.args.get('filter_name') or '').strip()

    query = PA_StaffDuties_Trn.query.options(
        joinedload(PA_StaffDuties_Trn.exam_center),
        joinedload(PA_StaffDuties_Trn.category),
        joinedload(PA_StaffDuties_Trn.staff_type),
    )
    if search_et_id:
        query = query.filter(PA_StaffDuties_Trn.fk_et_id == search_et_id)
    if filter_center:
        query = query.filter(PA_StaffDuties_Trn.fk_exam_center_id == filter_center)
    if filter_dept:
        query = query.filter(PA_StaffDuties_Trn.department == filter_dept)
    if filter_name:
        query = query.filter(PA_StaffDuties_Trn.staff_name.like(f'%{filter_name}%'))

    centers = PA_Exam_Center_Mst.query.filter_by(fk_et_id=search_et_id).order_by(PA_Exam_Center_Mst.name.asc()).all() if search_et_id else []
    dept_rows = db.session.query(PA_StaffDuties_Trn.department).filter(
        PA_StaffDuties_Trn.department != None,
        PA_StaffDuties_Trn.fk_et_id == search_et_id if search_et_id else True
    ).distinct().order_by(PA_StaffDuties_Trn.department.asc()).all()
    departments = [d[0] for d in dept_rows if d[0]]

    page = request.args.get('page', 1, type=int)
    all_duties = query.order_by(PA_StaffDuties_Trn.staff_name.asc()).limit(500).all() if search_et_id else []
    pagination = query.order_by(PA_StaffDuties_Trn.staff_name.asc()).paginate(page=page, per_page=15, error_out=False)
    duties_list = pagination.items

    return render_template('invigilator/swap_duties.html',
                           sessions=sessions,
                           ets=ets,
                           centers=centers,
                           departments=departments,
                           search_session_id=search_session_id,
                           search_et_id=search_et_id,
                           filter_center=filter_center,
                           filter_dept=filter_dept,
                           filter_name=filter_name,
                           all_duties=all_duties,
                           duties_list=duties_list,
                           pagination=pagination)

@invigilator_bp.route('/invigilator-reports', methods=['GET', 'POST'])
def invigilator_reports():
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).all()
    ets = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()
    
    report_data = []
    selected_session = request.args.get('session_id', type=int)
    selected_et = request.args.get('et_id', type=int)
    
    if request.method == 'POST':
        selected_session = request.form.get('session_id', type=int)
        selected_et = request.form.get('et_id', type=int)
        report_type = request.form.get('report_type')
        
        if report_type == '1':
            return redirect(url_for('invigilator_reports.download_main_duty_report_pdf', et_id=selected_et))
        elif report_type == '2':
            return redirect(url_for('invigilator_reports.download_icard_excel', et_id=selected_et))
        elif report_type == '3':
            return redirect(url_for('invigilator_reports.download_dept_wise_report_pdf', et_id=selected_et))
        elif report_type == '4':
            return redirect(url_for('invigilator_reports.download_category_wise_report_pdf', et_id=selected_et))
        elif report_type == '5':
            return redirect(url_for('invigilator_reports.download_center_name_list_pdf', et_id=selected_et))
        elif report_type == '6':
            return redirect(url_for('invigilator_reports.download_date_wise_attendance_pdf', et_id=selected_et))
        elif report_type == '7':
            return redirect(url_for('invigilator_reports.download_remuneration_wise_pdf', et_id=selected_et))
        elif report_type == '8':
            return redirect(url_for('invigilator_reports.download_contact_list_pdf', et_id=selected_et))
        elif report_type == '9':
            return redirect(url_for('invigilator_reports.download_control_room_staff_pdf', et_id=selected_et))
        elif report_type == '10':
            return redirect(url_for('invigilator_reports.download_duty_assigned_pdf', et_id=selected_et))
        else:
            flash('Please select a report type.', 'info')
            return redirect(url_for('invigilator.invigilator_reports', session_id=selected_session, et_id=selected_et))
        
    return render_template('invigilator/invigilator_reports.html',
                           sessions=sessions,
                           ets=ets,
                           selected_session=selected_session,
                           selected_et=selected_et,
                           report_data=report_data)









@invigilator_bp.route('/duty-letters', methods=['GET', 'POST'])
def duty_letters():
    sessions = AcademicSession.query.order_by(AcademicSession.session_name.desc()).all()
    ets = PA_ET_Master.query.order_by(PA_ET_Master.dated.desc()).all()
    staff_types = StaffType_Mst.query.order_by(StaffType_Mst.description.asc()).all()
    categories = StaffCategory_Mst.query.order_by(StaffCategory_Mst.description.asc()).all()
    
    letter_data = []
    selected_session = request.args.get('session_id', type=int)
    selected_et = request.args.get('et_id', type=int)
    selected_staff_type = request.args.get('staff_type_id', type=int)
    selected_category = request.args.get('category_id', type=int)
    
    if request.method == 'POST':
        selected_session = request.form.get('session_id', type=int)
        selected_et = request.form.get('et_id', type=int)
        selected_staff_type = request.form.get('staff_type_id', type=int)
        selected_category = request.form.get('category_id', type=int)
        return redirect(url_for('invigilator.duty_letters', session_id=selected_session, et_id=selected_et, staff_type_id=selected_staff_type, category_id=selected_category))
        
    dispatch_map = {}
    centers = []
    erp_masters = get_erp_filter_masters()
    if selected_et:
        query = PA_StaffDuties_Trn.query.options(
            joinedload(PA_StaffDuties_Trn.category),
            joinedload(PA_StaffDuties_Trn.exam_center)
        ).filter_by(fk_et_id=selected_et)
        if selected_staff_type:
            query = query.join(StaffCategory_Mst).filter(StaffCategory_Mst.fk_staff_type_id == selected_staff_type)
        if selected_category:
            query = query.filter(PA_StaffDuties_Trn.fk_staff_cat_id == selected_category)

        letter_data = query.order_by(PA_StaffDuties_Trn.staff_name.asc()).all()
        dispatch_map = get_dispatch_status_map(selected_et)
        centers = PA_Exam_Center_Mst.query.filter_by(fk_et_id=selected_et).order_by(
            db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
            PA_Exam_Center_Mst.order_by.asc(),
            PA_Exam_Center_Mst.name.asc(),
        ).all()

    return render_template('invigilator/duty_letters.html',
                           sessions=sessions,
                           ets=ets,
                           staff_types=staff_types,
                           categories=categories,
                           centers=centers,
                           erp_masters=erp_masters,
                           selected_session=selected_session,
                           selected_et=selected_et,
                           selected_staff_type=selected_staff_type,
                           selected_category=selected_category,
                           letter_data=letter_data,
                           dispatch_map=dispatch_map)


@invigilator_bp.route('/duty-letters/quick-assign', methods=['POST'])
def quick_assign_duty_from_letters():
    """Assign an Internal HAU ERP or External School Staff member to an Exam Role right from Duty Letters."""
    from app.models import PA_StaffDuties_Room_Details

    session_id = request.form.get('session_id', type=int)
    et_id = request.form.get('et_id', type=int)
    staff_type_id = request.form.get('staff_type_id', type=int)
    staff_cat_id = request.form.get('staff_cat_id', type=int)
    exam_center_id = request.form.get('exam_center_id', type=int)
    staff_mode = request.form.get('staff_mode', '0')
    emp_id = (request.form.get('emp_id') or '').strip()
    emp_code = (request.form.get('emp_code') or '').strip()
    ex_staff_id = request.form.get('ex_staff_id', type=int)
    staff_name = (request.form.get('staff_name') or '').strip()
    designation = (request.form.get('designation') or '').strip()
    department = (request.form.get('department') or '').strip()
    contact_no = (request.form.get('contact_no') or '').strip()
    from_date = (request.form.get('from_date') or '').strip()
    to_date = (request.form.get('to_date') or '').strip()
    rem_type = (request.form.get('rem_type') or '').strip()
    rate = request.form.get('rate', type=float) or 0.0
    amount = request.form.get('amount', type=float) or 0.0
    room_ids = request.form.getlist('room_ids')
    send_to_portal = request.form.get('send_to_portal') == '1'
    letter_no = (request.form.get('letter_no') or 'No. COE/ET-1/2025/475-1475').strip()

    ret_session = request.form.get('ret_session_id', type=int) or session_id
    ret_et = request.form.get('ret_et_id', type=int) or et_id
    ret_st = request.form.get('ret_staff_type_id', type=int)
    ret_cat = request.form.get('ret_category_id', type=int)

    if not et_id or not staff_cat_id or not exam_center_id or not staff_name:
        flash('Please select Entrance Test, Role in Exam, Exam Center, and an Employee.', 'error')
        return redirect(url_for('invigilator.duty_letters', session_id=ret_session, et_id=ret_et, staff_type_id=ret_st, category_id=ret_cat))

    et_obj = PA_ET_Master.query.get(et_id)
    if not et_obj:
        flash('Selected Entrance Test not found.', 'error')
        return redirect(url_for('invigilator.duty_letters'))
    if not session_id:
        session_id = et_obj.fk_session_id

    if not staff_type_id:
        cat_obj = StaffCategory_Mst.query.get(staff_cat_id)
        if cat_obj:
            staff_type_id = cat_obj.fk_staff_type_id

    if staff_mode == '0' and emp_id:
        is_ex = db.session.execute(
            text("SELECT TOP 1 1 FROM PA_Exemption_Detail WHERE FK_ETID = :et_id AND Emp_Id = :eid"),
            {'et_id': et_id, 'eid': emp_id},
        ).fetchone()
        if is_ex:
            flash(f'{staff_name} ({emp_code or emp_id}) is EXEMPTED from this Entrance Test duty and cannot be assigned.', 'error')
            return redirect(url_for('invigilator.duty_letters', session_id=ret_session, et_id=ret_et, staff_type_id=ret_st, category_id=ret_cat))

    # Normalize dd/mm/yyyy to dd/Mon/yyyy matching live PA_StaffDuties_Trn format if entered as dd/mm/yyyy
    def _fmt_db_date(dstr):
        for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%b/%Y'):
            try:
                return datetime.strptime(dstr, fmt).strftime('%d/%b/%Y')
            except ValueError:
                continue
        return dstr

    from_db = _fmt_db_date(from_date) if from_date else (et_obj.dated.strftime('%d/%b/%Y') if et_obj.dated else '')
    to_db = _fmt_db_date(to_date) if to_date else from_db

    # Auto-calculate amount if not provided
    if amount <= 0 and rate > 0:
        days = 1
        try:
            d1 = datetime.strptime(from_db, '%d/%b/%Y')
            d2 = datetime.strptime(to_db, '%d/%b/%Y')
            if d2 >= d1:
                days = (d2 - d1).days + 1
        except Exception:
            days = 1
        amount = rate * days if 'day' in rem_type.lower() else rate

    try:
        mst = PA_StaffDuties_Mst.query.filter_by(fk_session_id=session_id, fk_et_id=et_id).first()
        if not mst:
            max_mst_id = db.session.query(db.func.max(PA_StaffDuties_Mst.id)).scalar() or 0
            mst = PA_StaffDuties_Mst(id=max_mst_id + 1, fk_session_id=session_id, fk_et_id=et_id)
            db.session.add(mst)
            db.session.flush()

        max_dtl_id = db.session.query(db.func.max(PA_StaffDuties_Trn.id)).scalar() or 0
        dtl = PA_StaffDuties_Trn(
            id=max_dtl_id + 1,
            fk_staff_id=mst.id,
            staff_name=staff_name[:250],
            department=department[:250],
            designation=designation[:250],
            contact_no=contact_no[:50],
            staff_type_desc='Internal' if staff_mode == '0' else 'External',
            fk_exam_center_id=exam_center_id,
            fk_staff_type_id=staff_type_id,
            fk_staff_cat_id=staff_cat_id,
            fk_et_id=et_id,
            emp_id=emp_id if staff_mode == '0' else None,
            emp_code=emp_code if staff_mode == '0' else None,
            fk_ex_staff_id=ex_staff_id if staff_mode == '1' else None,
            remuneration_type=rem_type[:50],
            rate=rate,
            from_date=from_db,
            to_date=to_db,
            amount=amount,
        )
        db.session.add(dtl)
        db.session.flush()

        room_names = []
        for rid in room_ids:
            rm = PA_Exam_Center_Trn.query.get(rid)
            if rm:
                room_names.append(rm.room_no)
                max_rd_id = db.session.query(db.func.max(PA_StaffDuties_Room_Details.id)).scalar() or 0
                db.session.add(PA_StaffDuties_Room_Details(
                    id=max_rd_id + 1,
                    fk_room_id=rm.id,
                    room_no=rm.room_no,
                    fk_et_id=et_id,
                    fk_staff_id_mst=mst.id,
                    fk_trn_id=dtl.id,
                    emp_id=dtl.emp_id,
                    fk_ex_staff_id=dtl.fk_ex_staff_id,
                ))
        dtl.room_no = ", ".join(room_names)
        db.session.commit()

        cat_label = dtl.category.description if dtl.category else 'Selected Role'
        if staff_mode == '0' and send_to_portal and dtl.emp_id:
            sent_cnt, _ = dispatch_duty_letters_to_portal(
                et_obj, [dtl],
                sent_by=session.get('username') or session.get('user_id') or 'admin',
                letter_no=letter_no,
            )
            flash(f'Assigned {staff_name} as {cat_label} and sent Duty Letter to HAU ERP Employee Portal!', 'success')
        elif staff_mode == '1':
            flash(f'Assigned External Staff {staff_name} ({department}) as {cat_label}. Use PRINT (PDF) to print/hand over their Duty Letter.', 'success')
        else:
            flash(f'Assigned {staff_name} as {cat_label} successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error assigning duty: {str(e)}', 'error')

    return redirect(url_for('invigilator.duty_letters',
                            session_id=session_id,
                            et_id=et_id,
                            staff_type_id=ret_st,
                            category_id=ret_cat))


@invigilator_bp.route('/duty-letters/send-to-portal', methods=['POST'])
def send_duty_letters_to_portal():
    """Publish Invigilator Duty Letters directly to HAU ERP Employee Portals."""
    selected_session = request.form.get('session_id', type=int)
    selected_et = request.form.get('et_id', type=int)
    selected_staff_type = request.form.get('staff_type_id', type=int)
    selected_category = request.form.get('category_id', type=int)
    dispatch_mode = request.form.get('dispatch_mode', 'selected')
    letter_no = (request.form.get('letter_no') or 'No. COE/ET-1/2025/475-1475').strip()

    if not selected_et:
        flash('Please select an Entrance Test first.', 'error')
        return redirect(url_for('invigilator.duty_letters'))

    et = PA_ET_Master.query.get(selected_et)
    if not et:
        flash('Selected Entrance Test not found.', 'error')
        return redirect(url_for('invigilator.duty_letters'))

    attachment_file = None
    f = request.files.get('instruction_file')
    if f and f.filename:
        safe_name, upload_err = validate_upload_file(f, ALLOWED_DOC_EXTENSIONS)
        if upload_err:
            flash(upload_err, 'error')
            return redirect(url_for('invigilator.duty_letters', session_id=selected_session, et_id=selected_et, staff_type_id=selected_staff_type, category_id=selected_category))
        att_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'duty_letters')
        os.makedirs(att_dir, exist_ok=True)
        attachment_file = f"ET{selected_et}_{datetime.now().strftime('%Y%m%d%H%M%S')}_{safe_name}"
        f.save(os.path.join(att_dir, attachment_file))

    query = PA_StaffDuties_Trn.query.options(
        joinedload(PA_StaffDuties_Trn.category),
        joinedload(PA_StaffDuties_Trn.exam_center)
    ).filter_by(fk_et_id=selected_et)

    if dispatch_mode == 'selected':
        sel_ids = [int(x) for x in request.form.getlist('selected_duties') if str(x).isdigit()]
        if not sel_ids:
            flash('Please select at least one employee to send to their Employee Portal.', 'error')
            return redirect(url_for('invigilator.duty_letters', session_id=selected_session, et_id=selected_et, staff_type_id=selected_staff_type, category_id=selected_category))
        query = query.filter(PA_StaffDuties_Trn.id.in_(sel_ids))
    else:
        if selected_staff_type:
            query = query.join(StaffCategory_Mst).filter(StaffCategory_Mst.fk_staff_type_id == selected_staff_type)
        if selected_category:
            query = query.filter(PA_StaffDuties_Trn.fk_staff_cat_id == selected_category)

    duties = query.all()
    try:
        sent_cnt, skipped_ext = dispatch_duty_letters_to_portal(
            et, duties,
            sent_by=session.get('username') or session.get('user_id') or 'admin',
            letter_no=letter_no,
            attachment_file=attachment_file,
        )
        msg = f"Successfully sent {sent_cnt} Invigilator Duty Letter(s) to HAU ERP Employee Portals!"
        if skipped_ext:
            msg += f" ({skipped_ext} external staff skipped — no HAU ERP employee portal account.)"
        flash(msg, 'success' if sent_cnt else 'warning')
    except Exception as e:
        db.session.rollback()
        flash(f'Error sending duty letters to Employee Portals: {e}', 'error')

    return redirect(url_for('invigilator.duty_letters',
                            session_id=selected_session, et_id=selected_et,
                            staff_type_id=selected_staff_type, category_id=selected_category))

@invigilator_bp.route('/duty-letters/download-pdf')
def download_duty_letters_pdf():
    selected_et = request.args.get('et_id', type=int)
    selected_staff_type = request.args.get('staff_type_id', type=int)
    selected_category = request.args.get('category_id', type=int)

    if not selected_et:
        flash('Please select an Entrance Test first.', 'error')
        return redirect(url_for('invigilator.duty_letters'))

    et = PA_ET_Master.query.get(selected_et)
    query = PA_StaffDuties_Trn.query.options(
        joinedload(PA_StaffDuties_Trn.category),
        joinedload(PA_StaffDuties_Trn.exam_center)
    ).filter_by(fk_et_id=selected_et)
    
    if selected_staff_type:
        query = query.join(StaffCategory_Mst).filter(StaffCategory_Mst.fk_staff_type_id == selected_staff_type)
    if selected_category:
        query = query.filter(PA_StaffDuties_Trn.fk_staff_cat_id == selected_category)
        
    letter_data = query.order_by(PA_StaffDuties_Trn.staff_name.asc()).all()

    import io
    import os
    from flask import current_app
    sign_path = os.path.join(current_app.root_path, 'static', 'images', 'pawan_kumar_sign.png')
    pdf = generate_duty_letters_pdf(et, letter_data, sign_path=sign_path, now=datetime.now())
    if pdf:
        fname = safe_download_filename(f"Duty_Letters_{et.description if et else selected_et}.pdf", 'Duty_Letters.pdf')
        return send_file(io.BytesIO(pdf), download_name=fname, as_attachment=True, mimetype='application/pdf')
    return "Error generating PDF", 500

@invigilator_bp.route('/duty-letters/download-selected', methods=['GET', 'POST'])
def download_selected_duty_letters():
    selected_et = request.form.get('et_id', type=int) or request.args.get('et_id', type=int)
    
    if request.method == 'POST':
        selected_duty_ids = request.form.getlist('selected_duties')
    else:
        selected_duty_ids = request.args.getlist('selected_duties')
        
    if not selected_et or not selected_duty_ids:
        flash('Please select an Entrance Test and at least one employee.', 'error')
        return redirect(url_for('invigilator.duty_letters'))
        
    et = PA_ET_Master.query.get(selected_et)
    query = PA_StaffDuties_Trn.query.options(
        joinedload(PA_StaffDuties_Trn.category),
        joinedload(PA_StaffDuties_Trn.exam_center)
    ).filter(PA_StaffDuties_Trn.id.in_(selected_duty_ids))
    letter_data = query.order_by(PA_StaffDuties_Trn.staff_name.asc()).all()
    
    import io
    import os
    from flask import current_app
    sign_path = os.path.join(current_app.root_path, 'static', 'images', 'pawan_kumar_sign.png')
    pdf = generate_duty_letters_pdf(et, letter_data, sign_path=sign_path, now=datetime.now())
    if pdf:
        fname = safe_download_filename(f"Duty_Letters_{et.description if et else selected_et}_Selected.pdf", 'Duty_Letters_Selected.pdf')
        return send_file(io.BytesIO(pdf), download_name=fname, as_attachment=True, mimetype='application/pdf')
    return "Error generating PDF", 500

@invigilator_bp.route('/staff-duties-export/<int:et_id>')
def export_staff_duties(et_id):
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
    
    et = PA_ET_Master.query.get_or_404(et_id)
    duties = PA_StaffDuties_Trn.query.options(
        joinedload(PA_StaffDuties_Trn.exam_center),
        joinedload(PA_StaffDuties_Trn.category),
        joinedload(PA_StaffDuties_Trn.staff_type),
    ).join(PA_StaffDuties_Mst).outerjoin(
        PA_Exam_Center_Mst, PA_StaffDuties_Trn.fk_exam_center_id == PA_Exam_Center_Mst.id
    ).outerjoin(
        StaffCategory_Mst, PA_StaffDuties_Trn.fk_staff_cat_id == StaffCategory_Mst.id
    ).filter(
        PA_StaffDuties_Mst.fk_et_id == et_id
    ).order_by(
        db.case((PA_Exam_Center_Mst.order_by == None, 1), else_=0),
        PA_Exam_Center_Mst.order_by.asc(),
        db.case((StaffCategory_Mst.category_order == None, 1), else_=0),
        StaffCategory_Mst.category_order.asc(),
        PA_StaffDuties_Trn.rate.desc(),
        PA_StaffDuties_Trn.id.asc()
    ).all()
    
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Staff Duties List"
    
    headers = [
        'S.No', 'Academic Session', 'ET Name', 'Staff Type', 'Staff Type Name', 
        'Staff Category', 'ET Date', 'Name', 'Room No.', 'Staff Name', 
        'Department', 'Designation', 'Contact No.', 'From Date', 'To Date', 
        'Remuneration Type', 'Amount'
    ]
    
    header_font = Font(bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='4A6690', end_color='4A6690', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin'), 
        right=Side(style='thin'), 
        top=Side(style='thin'), 
        bottom=Side(style='thin')
    )
    align_center = Alignment(horizontal='center', vertical='center', wrap_text=True)
    align_left = Alignment(horizontal='left', vertical='center', wrap_text=True)
    
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = thin_border
        cell.alignment = align_center
        
    for index, duty in enumerate(duties, 1):
        session_name = et.session.session_name if et.session else ''
        et_name = et.description
        staff_type_internal = 'Internal' if duty.emp_id else 'External'
        staff_type_name = duty.staff_type.description if duty.staff_type else ''
        staff_cat = duty.category.description if duty.category else ''
        et_date = et.dated.strftime('%d/%m/%Y') if et.dated else ''
        center_name = duty.exam_center.name if duty.exam_center else ''
        room_no = duty.room_no or 'ALL'
        staff_name = duty.staff_name
        dept = duty.department
        desig = duty.designation
        contact = duty.contact_no
        from_d = duty.from_date
        to_d = duty.to_date
        rem_type = duty.remuneration_type
        amount = f"{duty.amount:.2f}" if duty.amount else "0.00"
        
        row_data = [
            index, sanitize_excel_cell(session_name), sanitize_excel_cell(et_name), staff_type_internal,
            sanitize_excel_cell(staff_type_name), sanitize_excel_cell(staff_cat), et_date,
            sanitize_excel_cell(center_name), sanitize_excel_cell(room_no), sanitize_excel_cell(staff_name),
            sanitize_excel_cell(dept), sanitize_excel_cell(desig), sanitize_excel_cell(contact),
            sanitize_excel_cell(from_d), sanitize_excel_cell(to_d), sanitize_excel_cell(rem_type), amount
        ]
        
        for col_num, val in enumerate(row_data, 1):
            cell = ws.cell(row=index+1, column=col_num, value=val)
            cell.border = thin_border
            if col_num in [1, 2, 7, 9, 13, 14, 15, 17]:
                cell.alignment = align_center
            else:
                cell.alignment = align_left
                
    for col_num, header in enumerate(headers, 1):
        max_length = len(str(header))
        for row in range(2, ws.max_row + 1):
            cell_val = str(ws.cell(row=row, column=col_num).value or '')
            if len(cell_val) > max_length:
                max_length = len(cell_val)
        adjusted_width = (max_length + 2)
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_num)].width = adjusted_width
        
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    
    fname = safe_download_filename(f"Staff_Duties_List_{et.description}.xlsx", "Staff_Duties_List.xlsx")
    return send_file(out, download_name=fname, as_attachment=True, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
