import os
from flask import Flask, request, session
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from app.config import Config

db = SQLAlchemy()
csrf = CSRFProtect()


class SubPathMiddleware:
    """
    Allows CCS HAU Pre-Admission to run seamlessly behind IIS ARR at /preadmission
    (with /pre_admission automatically redirecting to /preadmission/) while still
    working at root / on direct port :5013.
    """
    def __init__(self, wsgi_app, prefix='/preadmission', aliases=('/pre_admission',)):
        self.wsgi_app = wsgi_app
        self.prefix = '/' + prefix.strip('/')
        self.prefix_lower = self.prefix.lower()
        self.aliases = tuple('/' + a.strip('/').lower() for a in aliases if a)

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO', '') or ''
        path_lower = path.lower()
        qs = environ.get('QUERY_STRING', '')

        # Redirect alternate aliases (e.g. /pre_admission -> /preadmission/)
        for alias in self.aliases:
            if path_lower == alias or path_lower.startswith(alias + '/'):
                rest = path[len(alias):]
                target = self.prefix + (rest if rest.startswith('/') else '/' + rest)
                if qs:
                    target = f"{target}?{qs}"
                start_response('302 Found', [('Location', target), ('Content-Length', '0')])
                return [b'']

        # Normalize /preadmission -> /preadmission/
        if path_lower == self.prefix_lower:
            target = self.prefix + '/'
            if qs:
                target = f"{target}?{qs}"
            start_response('301 Moved Permanently', [('Location', target), ('Content-Length', '0')])
            return [b'']

        # Mount at /preadmission/... by setting SCRIPT_NAME and stripping prefix from PATH_INFO
        if path_lower.startswith(self.prefix_lower + '/'):
            environ['SCRIPT_NAME'] = self.prefix
            environ['PATH_INFO'] = path[len(self.prefix):] or '/'
            return self.wsgi_app(environ, start_response)

        # Optional explicit proxy header support (X-Script-Name)
        hdr_prefix = (environ.get('HTTP_X_SCRIPT_NAME') or '').strip().rstrip('/')
        if hdr_prefix and hdr_prefix.startswith('/'):
            environ['SCRIPT_NAME'] = hdr_prefix

        return self.wsgi_app(environ, start_response)


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    # Reflect HTML/CSS/JS template edits immediately without restarting the service
    _auto_reload = os.environ.get('PREADM_AUTO_RELOAD', 'true').lower() != 'false'
    app.config['TEMPLATES_AUTO_RELOAD'] = _auto_reload
    app.jinja_env.auto_reload = _auto_reload
    if _auto_reload:
        app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0

    # Trust 1 reverse proxy hop (IIS ARR) + mount seamlessly under /preadmission
    app.wsgi_app = SubPathMiddleware(
        ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=0),
        prefix=os.environ.get('APP_PREFIX', '/preadmission'),
        aliases=('/pre_admission',),
    )

    db.init_app(app)
    csrf.init_app(app)

    from app.blueprints.main import main_bp
    app.register_blueprint(main_bp)

    from app.blueprints.config_mgmt import config_mgmt_bp
    app.register_blueprint(config_mgmt_bp)

    from app.blueprints.transactions import transactions_bp
    app.register_blueprint(transactions_bp)

    from app.blueprints.seat_allocation import seat_allocation_bp
    app.register_blueprint(seat_allocation_bp)

    from app.blueprints.invigilator import invigilator_bp
    app.register_blueprint(invigilator_bp)

    from app.blueprints.merit_reports import merit_reports_bp
    app.register_blueprint(merit_reports_bp)

    from app.blueprints.reports import reports_bp
    app.register_blueprint(reports_bp)

    from app.blueprints.invigilator_reports import invigilator_reports_bp
    app.register_blueprint(invigilator_reports_bp)

    from app.blueprints.online_admission import online_admission_bp
    app.register_blueprint(online_admission_bp)

    from app.blueprints.answer_key import answer_key_bp
    app.register_blueprint(answer_key_bp)

    # OWASP Security Response Headers
    @app.after_request
    def _apply_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'geolocation=(), microphone=(), camera=()')
        # Prevent browser caching of authenticated HTML pages (sensitive student/payment data)
        if not request.path.startswith('/static/') and (
            session.get('user_id') or session.get('candidate_id')
        ):
            ct = (response.headers.get('Content-Type') or '').lower()
            if 'text/html' in ct or 'application/json' in ct:
                response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
                response.headers['Pragma'] = 'no-cache'
        return response

    # Clean OWASP error responses (avoid leaking stack traces)
    @app.errorhandler(403)
    def _err_403(e):
        return 'Access denied.', 403

    @app.errorhandler(404)
    def _err_404(e):
        return 'Requested page not found.', 404

    @app.errorhandler(413)
    def _err_413(e):
        return 'Uploaded file exceeds the maximum allowed size (16 MB).', 413

    @app.errorhandler(500)
    def _err_500(e):
        db.session.rollback()
        return 'An internal server error occurred. Please try again or contact the administrator.', 500

    return app
