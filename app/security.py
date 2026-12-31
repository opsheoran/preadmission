"""
Centralized OWASP security helpers for CCS HAU Pre-Admission Portal.
Provides:
- Persistent cryptographic SECRET_KEY helper
- Sliding-window login brute-force rate limiter (OWASP A07)
- Safe upload validation & filename sanitization (OWASP A01 / A08)
- HTML & CSV/Excel formula injection sanitization (OWASP A03)
- Safe Content-Disposition header helper (CRLF injection prevention)
"""
from collections import defaultdict, deque
import html
import os
import re
import secrets
import threading
import time
from werkzeug.utils import secure_filename

_RATE_LOCK = threading.Lock()
_FAILED_LOGINS = defaultdict(deque)
MAX_LOGIN_ATTEMPTS = 10
LOGIN_WINDOW_SECONDS = 300  # 5 minutes

FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')

ALLOWED_DOC_EXTENSIONS = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.jpg', '.jpeg', '.png'}
ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png'}


def load_or_create_secret_key(base_dir: str) -> str:
    """Return SECRET_KEY from environment or a persisted 256-bit key in instance/."""
    env_key = os.environ.get('SECRET_KEY', '').strip()
    if env_key:
        return env_key
    inst_dir = os.path.join(base_dir, 'instance')
    key_path = os.path.join(inst_dir, '.secret_key')
    try:
        if os.path.isfile(key_path):
            val = open(key_path, 'r', encoding='utf-8').read().strip()
            if len(val) >= 32:
                return val
        os.makedirs(inst_dir, exist_ok=True)
        new_key = secrets.token_hex(32)
        with open(key_path, 'w', encoding='utf-8') as f:
            f.write(new_key)
        return new_key
    except OSError:
        return secrets.token_hex(32)


def is_rate_limited(key: str) -> bool:
    """Check if a login key (ip:username) has exceeded MAX_LOGIN_ATTEMPTS in window."""
    now = time.monotonic()
    with _RATE_LOCK:
        dq = _FAILED_LOGINS[key]
        while dq and (now - dq[0]) > LOGIN_WINDOW_SECONDS:
            dq.popleft()
        return len(dq) >= MAX_LOGIN_ATTEMPTS


def record_failed_login(key: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        dq = _FAILED_LOGINS[key]
        while dq and (now - dq[0]) > LOGIN_WINDOW_SECONDS:
            dq.popleft()
        dq.append(now)


def clear_failed_logins(key: str) -> None:
    with _RATE_LOCK:
        _FAILED_LOGINS.pop(key, None)


def sanitize_excel_cell(val) -> str:
    """Prevent CSV/Excel Formula Injection (DDE/Macro) on exported string cells."""
    if val is None:
        return ''
    s = str(val)
    stripped = s.lstrip(' ')
    if stripped and stripped[0] in FORMULA_PREFIXES:
        # Allow legitimate negative numbers like -5 or -12.50
        if stripped[0] == '-' and re.fullmatch(r'-\d+(\.\d+)?', stripped):
            return s
        return "'" + s
    return s


def escape_html_cell(val, empty: str = '') -> str:
    """Escape HTML special chars AND neutralize Excel formula injection for .xls HTML exports."""
    if val is None or val == '':
        return empty
    return html.escape(sanitize_excel_cell(val), quote=True)


def safe_download_filename(name: str, default: str = 'report.pdf') -> str:
    """Strip CR/LF, quotes, and unsafe path chars for HTTP Content-Disposition headers."""
    if not name:
        return default
    cleaned = re.sub(r'[\r\n"\\/:*?<>|]+', '_', str(name)).strip(' ._')
    return cleaned or default


def validate_upload_file(file_storage, allowed_exts=None):
    """
    Validate an uploaded Werkzeug FileStorage object.
    Returns (safe_filename, error_message).
    """
    if allowed_exts is None:
        allowed_exts = ALLOWED_DOC_EXTENSIONS
    if not file_storage or not file_storage.filename:
        return None, 'No file selected.'
    raw_name = file_storage.filename
    if '\x00' in raw_name:
        return None, 'Invalid file name.'
    safe_name = secure_filename(os.path.basename(raw_name))
    if not safe_name or '.' not in safe_name:
        return None, 'Invalid file name or missing extension.'
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in allowed_exts:
        return None, f'File type "{ext}" is not allowed. Allowed: {", ".join(sorted(allowed_exts))}.'
    return safe_name, None
