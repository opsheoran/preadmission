from datetime import timedelta
import os
import re

from app.security import load_or_create_secret_key

_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def _clean_db_uri(uri: str) -> str:
    # Strip accidental spaces after '?' or '&' in query keys (e.g. '? driver=')
    return re.sub(r'([?&])\s+', r'\1', uri.strip())


class Config:
    SECRET_KEY = load_or_create_secret_key(_BASE_DIR)

    # Default to SQL Server HAU_PreAdmission. Adjust credentials as needed.
    SQLALCHEMY_DATABASE_URI = _clean_db_uri(
        os.environ.get('DATABASE_URL') or
        'mssql+pyodbc://localhost/HAU_Preadmission_Client_Backup?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes&TrustServerCertificate=yes'
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Connection pool health & concurrency tuning
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_size': 15,
        'max_overflow': 25,
        'pool_recycle': 1800,
    }

    # OWASP Session & Cookie Hardening
    SESSION_COOKIE_NAME = 'haupa_session'
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = os.environ.get('SESSION_COOKIE_SECURE', '').lower() in ('1', 'true', 'yes')
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # OWASP Upload Limit (16 MB max payload to prevent DoS)
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024

    # Static asset browser caching (1 hour)
    SEND_FILE_MAX_AGE_DEFAULT = 3600
