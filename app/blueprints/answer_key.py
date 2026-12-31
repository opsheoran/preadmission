import io
import os
from datetime import datetime
from flask import Blueprint, render_template, request, flash, redirect, url_for, send_from_directory, abort, Response, session
from werkzeug.utils import secure_filename
from app import db
from app.security import ALLOWED_DOC_EXTENSIONS, validate_upload_file
from sqlalchemy import text
from app.models import AnswerKeyMst, AppearedKeyDetails, PARegistrationMst

answer_key_bp = Blueprint('answer_key', __name__, url_prefix='/answer_key')


@answer_key_bp.before_request
def check_answer_key_auth():
    # Admin routes strictly require admin login; file downloads require admin or candidate login
    if request.endpoint in ('answer_key.view_file', 'answer_key.view_objection_file'):
        if not (session.get('user_id') or session.get('candidate_id')):
            flash('Please login to access this file.', 'error')
            return redirect(url_for('main.login'))
        return None
    if not session.get('user_id'):
        flash('Please login to access Answer Key management.', 'error')
        return redirect(url_for('main.login'))
    return None

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'uploads', 'answer_keys')
OBJECTION_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'uploads', 'objections')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OBJECTION_FOLDER, exist_ok=True)

def get_masters():
    try:
        sessions = db.session.execute(text("SELECT pk_sessionid as id, description as name FROM LUP_AcademicSession_Mst ORDER BY pk_sessionid DESC")).mappings().all()
        degrees = db.session.execute(text("SELECT pk_degreeid as id, description as name FROM ACD_Degree_Mst WHERE active=1 ORDER BY description")).mappings().all()
        colleges = db.session.execute(text("SELECT Pk_CollegeID as id, CollegeName as name FROM PA_College_Mst ORDER BY CollegeName")).mappings().all()
        specializations = db.session.execute(text("SELECT Pk_SID as id, Specialization as name FROM PA_Specialization_mst ORDER BY Specialization")).mappings().all()
        exam_types = db.session.execute(text("SELECT Pk_ETID as id, Description as name FROM PA_ET_Master ORDER BY Description")).mappings().all()
        return sessions, degrees, colleges, specializations, exam_types
    except Exception as e:
        print("Error fetching masters:", e)
        return [], [], [], [], []

def resolve_names(records, sessions, degrees, colleges, specializations, exam_types):
    session_map = {str(s['id']): s['name'] for s in sessions}
    degree_map = {str(d['id']): d['name'] for d in degrees}
    college_map = {str(c['id']): c['name'] for c in colleges}
    spec_map = {str(s['id']): s['name'] for s in specializations}
    exam_map = {str(e['id']): e['name'] for e in exam_types}

    enriched = []
    for r in records:
        d = {
            'id': r.id,
            'session': r.session_id,
            'session_name': session_map.get(str(r.session_id), ''),
            'degree_type': r.degree_id,
            'degree_type_name': degree_map.get(str(r.degree_id), ''),
            'college': r.college_id,
            'college_name': college_map.get(str(r.college_id), ''),
            'specialization': r.specialization_id,
            'specialization_name': spec_map.get(str(r.specialization_id), ''),
            'exam_type': r.exam_type_id,
            'exam_type_name': exam_map.get(str(r.exam_type_id), ''),
            'from_date': r.from_date.strftime('%Y-%m-%d') if r.from_date else '',
            'to_date': r.to_date.strftime('%Y-%m-%d') if r.to_date else '',
            'file_name': r.file_name
        }
        enriched.append(d)
    return enriched


@answer_key_bp.route('/upload', methods=['GET', 'POST'])
def upload_answer_key():
    sessions, degrees, colleges, specializations, exam_types = get_masters()

    if request.method == 'POST':
        # DELETE
        if 'delete' in request.form:
            try:
                record_id = int(request.form.get('id'))
                record = AnswerKeyMst.query.get(record_id)
                if record:
                    if record.file_name:
                        safe_old = secure_filename(os.path.basename(record.file_name))
                        if safe_old:
                            try:
                                os.remove(os.path.join(UPLOAD_FOLDER, safe_old))
                            except OSError:
                                pass
                    db.session.delete(record)
                    db.session.commit()
                    flash('Answer key deleted successfully.', 'success')
            except Exception as e:
                db.session.rollback()
                flash('Error deleting record.', 'error')
            return redirect(url_for('answer_key.upload_answer_key'))

        # SAVE/UPDATE
        session_val = request.form.get('session', '').strip()
        degree_type = request.form.get('degree_type', '').strip()
        college = request.form.get('college', '').strip()
        specialization = request.form.get('specialization', '').strip()
        exam_type = request.form.get('exam_type', '').strip()
        from_date = request.form.get('from_date', '').strip()
        to_date = request.form.get('to_date', '').strip()

        if not session_val or not degree_type or not from_date or not to_date:
            flash('Academic Session, Degree Type, From Date and To Date are required.', 'error')
            records = AnswerKeyMst.query.all()
            enriched = resolve_names(records, sessions, degrees, colleges, specializations, exam_types)
            return render_template('answer_key/upload_answer_key.html',
                                   records=enriched,
                                   sessions=sessions, degrees=degrees,
                                   colleges=colleges, specializations=specializations,
                                   exam_types=exam_types)

        file = request.files.get('file')
        filename = request.form.get('existing_file', '').strip()
        record_id_str = request.form.get('id', '').strip()

        if file and file.filename:
            safe_name, upload_err = validate_upload_file(file, ALLOWED_DOC_EXTENSIONS)
            if upload_err:
                flash(upload_err, 'error')
                return redirect(url_for('answer_key.upload_answer_key'))
            filename = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{safe_name}"
            file.save(os.path.join(UPLOAD_FOLDER, filename))

        from_date_dt = datetime.strptime(from_date, '%Y-%m-%d') if from_date else None
        to_date_dt = datetime.strptime(to_date, '%Y-%m-%d') if to_date else None

        if record_id_str:
            record = AnswerKeyMst.query.get(int(record_id_str))
            if record:
                record.session_id = session_val
                record.degree_id = degree_type
                record.college_id = college if college else None
                record.specialization_id = specialization if specialization else None
                record.exam_type_id = exam_type if exam_type else None
                record.from_date = from_date_dt
                record.to_date = to_date_dt
                record.file_name = filename
                flash('Answer key updated successfully.', 'success')
        else:
            new_record = AnswerKeyMst(
                session_id=session_val,
                degree_id=degree_type,
                college_id=college if college else None,
                specialization_id=specialization if specialization else None,
                exam_type_id=exam_type if exam_type else None,
                from_date=from_date_dt,
                to_date=to_date_dt,
                file_name=filename,
                is_active=True
            )
            db.session.add(new_record)
            flash('Answer key uploaded successfully.', 'success')

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            flash('Database error while saving.', 'error')

        return redirect(url_for('answer_key.upload_answer_key'))

    records = AnswerKeyMst.query.all()
    enriched = resolve_names(records, sessions, degrees, colleges, specializations, exam_types)
    return render_template('answer_key/upload_answer_key.html',
                           records=enriched,
                           sessions=sessions, degrees=degrees,
                           colleges=colleges, specializations=specializations,
                           exam_types=exam_types)

@answer_key_bp.route('/file/<path:filename>')
def view_file(filename):
    safe_name = secure_filename(filename)
    if not safe_name:
        abort(404)
    return send_from_directory(UPLOAD_FOLDER, safe_name)

@answer_key_bp.route('/objection-file/<path:filename>')
def view_objection_file(filename):
    safe_name = secure_filename(filename)
    if not safe_name:
        abort(404)
    return send_from_directory(OBJECTION_FOLDER, safe_name)

@answer_key_bp.route('/details', methods=['GET', 'POST'])
def answer_key_details():
    sessions, degrees, colleges, specializations, exam_types = get_masters()

    objections = []
    error_msg = None
    selected_session = ''
    selected_degree_type = ''
    selected_college = ''
    selected_specialization = ''
    selected_exam_type = ''

    if request.method == 'POST':
        action = request.form.get('action', 'view')
        selected_session = request.form.get('session', '').strip()
        selected_degree_type = request.form.get('degree_type', '').strip()
        selected_college = request.form.get('college', '').strip()
        selected_specialization = request.form.get('specialization', '').strip()
        selected_exam_type = request.form.get('exam_type', '').strip()

        if not selected_session or not selected_degree_type:
            error_msg = 'Please select Academic Session and Degree Type.'
        else:
            try:
                query = db.session.query(
                    AppearedKeyDetails.question_book_series.label('booklet_series'),
                    AppearedKeyDetails.question_no.label('question_no'),
                    AppearedKeyDetails.correct_option_univ.label('correct_option_university'),
                    AppearedKeyDetails.correct_option_candidate.label('correct_option_candidate'),
                    AppearedKeyDetails.remarks.label('objection_text'),
                    AppearedKeyDetails.upload_document.label('file_name')
                ).join(PARegistrationMst, AppearedKeyDetails.reg_id == PARegistrationMst.id)

                query = query.filter(PARegistrationMst.fk_sessionid == selected_session)
                query = query.filter(PARegistrationMst.fk_dtypeid == selected_degree_type)

                if selected_college:
                    query = query.filter(PARegistrationMst.fk_CollegID == selected_college)
                if selected_specialization:
                    query = query.filter(PARegistrationMst.fk_SId == selected_specialization)
                if selected_exam_type:
                    query = query.filter(PARegistrationMst.fk_degreeid == selected_exam_type)

                query = query.order_by(AppearedKeyDetails.question_no.asc())
                objections = [dict(r) for r in query.all()]

            except Exception as e:
                print("Error fetching objections:", e)
                error_msg = 'Error retrieving data. Please try again.'

        if action == 'export' and objections and not error_msg:
            import csv
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow([
                'S.No.', 'Question Booklet Series', 'Question Number',
                'Correct Option As Per University', 'Correct Option As Per Candidate',
                'Objection'
            ])
            for i, o in enumerate(objections, 1):
                writer.writerow([
                    i,
                    o.get('booklet_series', ''),
                    o.get('question_no', ''),
                    o.get('correct_option_university', ''),
                    o.get('correct_option_candidate', ''),
                    o.get('objection_text', ''),
                ])
            return Response(
                output.getvalue(),
                mimetype='text/csv',
                headers={'Content-Disposition': 'attachment; filename=answer_key_objections.csv'}
            )

    return render_template('answer_key/answer_key_details.html',
                           objections=objections,
                           error_msg=error_msg,
                           sessions=sessions,
                           degrees=degrees,
                           colleges=colleges,
                           specializations=specializations,
                           exam_types=exam_types,
                           selected_session=selected_session,
                           selected_degree_type=selected_degree_type,
                           selected_college=selected_college,
                           selected_specialization=selected_specialization,
                           selected_exam_type=selected_exam_type)
