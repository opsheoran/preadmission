"""
Legacy `/online/*` routes redirected cleanly to the active candidate portal
(`/candidate_*` in `main.py`) so old bookmarks never hit 500 TemplateNotFound.
"""
from flask import Blueprint, jsonify, redirect, url_for
from app.models import Degree

online_admission_bp = Blueprint('online_admission', __name__, url_prefix='/online')


@online_admission_bp.route('/')
def landing():
    return redirect(url_for('main.candidate_landing'))


@online_admission_bp.route('/get_degrees/<int:dtype_id>')
def get_degrees(dtype_id):
    degrees = Degree.query.filter_by(fk_dtypeid=dtype_id, active=True).all()
    return jsonify([{'id': d.id, 'name': d.name} for d in degrees])


@online_admission_bp.route('/register', methods=['GET', 'POST'])
def register():
    return redirect(url_for('main.candidate_register'))


@online_admission_bp.route('/login', methods=['GET', 'POST'])
def login():
    return redirect(url_for('main.candidate_login'))


@online_admission_bp.route('/dashboard')
def dashboard():
    return redirect(url_for('main.candidate_dashboard'))
