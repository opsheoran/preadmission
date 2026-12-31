"""
Cross-database bridge between CCS HAU Pre-Admission (`HAU_Preadmission_Client_Backup`)
and CCS HAU Main ERP (`HAU_Client_Backup`).

Capabilities:
1. Live Exam Duty Staff Fetch from HAU ERP (`SAL_Employee_Mst` + Location, Dept,
   Designation, Nature, Posting City, Controlling Office, Grade, Gender, Contact).
2. Automatic cross-checking of `PA_Exemption_Detail` and existing `PA_StaffDuties_Trn`
   assignments for the selected Entrance Test.
3. Portal Duty Letter Dispatch (`PA_Portal_DutyLetter_Dispatch`): pushes assigned
   Invigilator Duty Letters directly to employees' HAU ERP Employee Portals and
   tracks receipt / acknowledgment status in real time.
"""
import os
import re
import time
from datetime import datetime
from sqlalchemy import text
from app import db

_ERP_DB_RAW = os.environ.get('ERP_DB_NAME', 'HAU_Client_Backup').strip()
ERP_DB = _ERP_DB_RAW if re.fullmatch(r'[A-Za-z0-9_]+', _ERP_DB_RAW) else 'HAU_Client_Backup'

_MASTER_CACHE = {'ts': 0.0, 'data': None}
_MASTER_TTL = 300.0  # 5 minutes
_TABLE_ENSURED = False


def ensure_portal_dispatch_table() -> bool:
    """Create PA_Portal_DutyLetter_Dispatch table once if it does not exist."""
    global _TABLE_ENSURED
    if _TABLE_ENSURED:
        return True
    try:
        db.session.execute(text("""
            IF NOT EXISTS (
                SELECT 1 FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_NAME = 'PA_Portal_DutyLetter_Dispatch'
            )
            BEGIN
                CREATE TABLE PA_Portal_DutyLetter_Dispatch (
                    Pk_DispatchID INT IDENTITY(1,1) PRIMARY KEY,
                    Fk_TrnID INT NOT NULL,
                    Fk_ETID INT NOT NULL,
                    Fk_SessionID INT NULL,
                    Emp_Id VARCHAR(50) NOT NULL,
                    EmpCode VARCHAR(50) NULL,
                    StaffName NVARCHAR(250) NOT NULL,
                    Department NVARCHAR(250) NULL,
                    Designation NVARCHAR(250) NULL,
                    ContactNo VARCHAR(30) NULL,
                    ExamCenter NVARCHAR(300) NULL,
                    DutyCategory NVARCHAR(200) NULL,
                    RoomNo NVARCHAR(200) NULL,
                    ETName NVARCHAR(200) NULL,
                    ETDate VARCHAR(30) NULL,
                    FromDate VARCHAR(30) NULL,
                    ToDate VARCHAR(30) NULL,
                    LetterNo VARCHAR(120) NULL,
                    AttachmentFile NVARCHAR(255) NULL,
                    SentBy VARCHAR(100) NULL,
                    SentAt DATETIME NOT NULL DEFAULT GETDATE(),
                    IsAcknowledged BIT NOT NULL DEFAULT 0,
                    AcknowledgedAt DATETIME NULL
                );
                CREATE INDEX IX_PA_PortalDispatch_Emp ON PA_Portal_DutyLetter_Dispatch (Emp_Id, EmpCode);
                CREATE UNIQUE INDEX UX_PA_PortalDispatch_Trn ON PA_Portal_DutyLetter_Dispatch (Fk_TrnID);
            END
        """))
        db.session.commit()
        _TABLE_ENSURED = True
        return True
    except Exception as e:
        db.session.rollback()
        print(f"ensure_portal_dispatch_table warning: {e}")
        return False


def get_erp_filter_masters():
    """Return cached live master lists from HAU ERP for Employee Search filters."""
    now = time.monotonic()
    if _MASTER_CACHE['data'] is not None and (now - _MASTER_CACHE['ts']) < _MASTER_TTL:
        return _MASTER_CACHE['data']

    def _fetch(sql):
        try:
            rows = db.session.execute(text(sql)).mappings().all()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"ERP master fetch warning: {e}")
            return []

    data = {
        'locations': _fetch(f"SELECT pk_locid AS id, LTRIM(RTRIM(locname)) AS name FROM [{ERP_DB}].dbo.Location_Mst WHERE locname IS NOT NULL AND LTRIM(RTRIM(locname)) <> '' ORDER BY locname"),
        'departments': _fetch(f"SELECT pk_deptid AS id, LTRIM(RTRIM(description)) AS name FROM [{ERP_DB}].dbo.Department_Mst WHERE description IS NOT NULL AND LTRIM(RTRIM(description)) <> '' ORDER BY description"),
        'designations': _fetch(f"SELECT pk_desgid AS id, LTRIM(RTRIM(designation)) AS name FROM [{ERP_DB}].dbo.SAL_Designation_Mst WHERE designation IS NOT NULL AND LTRIM(RTRIM(designation)) <> '' ORDER BY designation"),
        'natures': _fetch(f"SELECT pk_natureid AS id, LTRIM(RTRIM(nature)) AS name FROM [{ERP_DB}].dbo.SAL_Nature_Mst WHERE nature IS NOT NULL AND LTRIM(RTRIM(nature)) <> '' ORDER BY nature"),
        'cities': _fetch(f"SELECT pk_cityid AS id, LTRIM(RTRIM(cityname)) AS name FROM [{ERP_DB}].dbo.SAL_City_Mst WHERE cityname IS NOT NULL AND LTRIM(RTRIM(cityname)) <> '' ORDER BY cityname"),
        'controlling': _fetch(f"SELECT pk_Controllid AS id, LTRIM(RTRIM(description)) AS name FROM [{ERP_DB}].dbo.Sal_ControllingOffice_Mst WHERE description IS NOT NULL AND LTRIM(RTRIM(description)) <> '' ORDER BY description"),
        'grades': _fetch(f"SELECT pk_gradeid AS id, LTRIM(RTRIM(gradename)) AS name FROM [{ERP_DB}].dbo.SAL_Grade_Mst WHERE gradename IS NOT NULL AND LTRIM(RTRIM(gradename)) <> '' AND LTRIM(RTRIM(gradename)) <> '-' ORDER BY gradename"),
    }
    _MASTER_CACHE['data'] = data
    _MASTER_CACHE['ts'] = now
    return data


def search_erp_employees(filters: dict, et_id=None, exclude_exempted: bool = False, limit: int = 200):
    """
    Search active CCS HAU employees directly from HAU ERP (`SAL_Employee_Mst`)
    with all live Invigilator filter fields + ET Exemption / Allocation badges.
    """
    where = ["ISNULL(e.employeeleftstatus, 'N') = 'N'"]
    params = {}

    emp_code = (filters.get('emp_code') or '').strip()
    emp_name = (filters.get('emp_name') or '').strip()
    dept_id = (filters.get('dept_id') or '').strip()
    desig_id = (filters.get('desig_id') or '').strip()
    loc_id = (filters.get('loc_id') or '').strip()
    city_id = (filters.get('city_id') or '').strip()
    nature_id = (filters.get('nature_id') or '').strip()
    controlling_id = (filters.get('controlling_id') or '').strip()
    grade_id = (filters.get('grade_id') or '').strip()
    grade_pay = (filters.get('grade_pay') or '').strip()
    gender = (filters.get('gender') or '').strip().upper()

    if emp_code:
        where.append("(e.empcode LIKE :emp_code OR e.pk_empid LIKE :emp_code OR e.manualempcode LIKE :emp_code)")
        params['emp_code'] = f"%{emp_code}%"
    if emp_name:
        where.append("e.empname LIKE :emp_name")
        params['emp_name'] = f"%{emp_name}%"
    if dept_id and dept_id != '0':
        where.append("e.fk_deptid = :dept_id")
        params['dept_id'] = dept_id
    if desig_id and desig_id != '0':
        where.append("e.fk_desgid = :desig_id")
        params['desig_id'] = desig_id
    if loc_id and loc_id != '0':
        where.append("e.fk_locid = :loc_id")
        params['loc_id'] = loc_id
    if city_id and city_id != '0':
        where.append("e.fk_cityid = :city_id")
        params['city_id'] = city_id
    if nature_id and nature_id != '0':
        where.append("e.fk_natureid = :nature_id")
        params['nature_id'] = nature_id
    if controlling_id and controlling_id != '0':
        where.append("e.fk_controllingid = :controlling_id")
        params['controlling_id'] = controlling_id
    if grade_id and grade_id != '0':
        where.append("e.fk_gradeid = :grade_id")
        params['grade_id'] = grade_id
    if grade_pay:
        try:
            params['grade_pay'] = float(grade_pay)
            where.append("ISNULL(e.gradepay, 0) >= :grade_pay")
        except ValueError:
            pass
    if gender in ('M', 'F'):
        where.append("UPPER(LEFT(LTRIM(RTRIM(ISNULL(o.gender, ''))), 1)) = :gender")
        params['gender'] = gender

    safe_limit = max(1, min(int(limit or 200), 500))

    # Fetch exempted & already-allocated employee IDs for the given ET
    exempted_ids = set()
    assigned_map = {}
    if et_id:
        try:
            ex_rows = db.session.execute(
                text("SELECT Emp_Id FROM PA_Exemption_Detail WHERE FK_ETID = :et_id AND Emp_Id IS NOT NULL"),
                {'et_id': int(et_id)},
            ).fetchall()
            exempted_ids = {str(r[0]).strip() for r in ex_rows if r[0]}
        except Exception:
            pass
        try:
            as_rows = db.session.execute(
                text("""
                    SELECT t.Emp_Id, c.Name AS center_name, sc.Description AS cat_name
                    FROM PA_StaffDuties_Trn t
                    LEFT JOIN PA_Exam_Center_Mst c ON t.fk_examCenterId = c.pk_examCenterId
                    LEFT JOIN StaffCategory_Mst sc ON t.Fk_StaffCatID = sc.Pk_StaffCatID
                    WHERE t.Fk_ETID = :et_id AND t.Emp_Id IS NOT NULL AND LTRIM(RTRIM(t.Emp_Id)) <> ''
                """),
                {'et_id': int(et_id)},
            ).fetchall()
            for r in as_rows:
                assigned_map[str(r[0]).strip()] = f"{r[2] or 'Assigned'} @ {r[1] or ''}".strip(' @')
        except Exception:
            pass

    sql = f"""
        SELECT TOP ({safe_limit})
            LTRIM(RTRIM(e.pk_empid)) AS emp_id,
            LTRIM(RTRIM(ISNULL(e.empcode, ''))) AS emp_code,
            LTRIM(RTRIM(ISNULL(e.empname, ''))) AS staff_name,
            LTRIM(RTRIM(ISNULL(d.description, ''))) AS department,
            LTRIM(RTRIM(ISNULL(ds.designation, ''))) AS designation,
            LTRIM(RTRIM(ISNULL(l.locname, ''))) AS location,
            LTRIM(RTRIM(ISNULL(c.cityname, ''))) AS city,
            LTRIM(RTRIM(ISNULL(n.nature, ''))) AS nature,
            LTRIM(RTRIM(ISNULL(co.description, ''))) AS controlling,
            ISNULL(e.gradepay, 0) AS grade_pay,
            UPPER(LEFT(LTRIM(RTRIM(ISNULL(o.gender, ''))), 1)) AS gender,
            COALESCE(
                NULLIF(LTRIM(RTRIM(o.corresContactNo)), ''),
                NULLIF(LTRIM(RTRIM(o.permanentContactNo)), ''),
                NULLIF(LTRIM(RTRIM(e.permanentcontactno)), ''),
                ''
            ) AS contact_no,
            LTRIM(RTRIM(ISNULL(e.email, ''))) AS email
        FROM [{ERP_DB}].dbo.SAL_Employee_Mst e
        LEFT JOIN [{ERP_DB}].dbo.Department_Mst d ON e.fk_deptid = d.pk_deptid
        LEFT JOIN [{ERP_DB}].dbo.SAL_Designation_Mst ds ON e.fk_desgid = ds.pk_desgid
        LEFT JOIN [{ERP_DB}].dbo.Location_Mst l ON e.fk_locid = l.pk_locid
        LEFT JOIN [{ERP_DB}].dbo.SAL_City_Mst c ON e.fk_cityid = c.pk_cityid
        LEFT JOIN [{ERP_DB}].dbo.SAL_Nature_Mst n ON e.fk_natureid = n.pk_natureid
        LEFT JOIN [{ERP_DB}].dbo.Sal_ControllingOffice_Mst co ON e.fk_controllingid = co.pk_Controllid
        LEFT JOIN [{ERP_DB}].dbo.SAL_EmployeeOther_Details o ON e.pk_empid = o.fk_empid
        WHERE {' AND '.join(where)}
        ORDER BY e.empname ASC
    """
    try:
        rows = db.session.execute(text(sql), params).mappings().all()
    except Exception as e:
        print(f"search_erp_employees error: {e}")
        return []

    results = []
    for r in rows:
        eid = r['emp_id']
        is_ex = eid in exempted_ids
        if exclude_exempted and is_ex:
            continue
        results.append({
            'emp_id': eid,
            'emp_code': r['emp_code'] or eid,
            'staff_name': r['staff_name'],
            'department': r['department'],
            'designation': r['designation'],
            'location': r['location'],
            'city': r['city'],
            'nature': r['nature'],
            'controlling': r['controlling'],
            'grade_pay': float(r['grade_pay'] or 0),
            'gender': r['gender'] or '',
            'contact_no': r['contact_no'],
            'email': r['email'],
            'is_exempted': is_ex,
            'assigned_info': assigned_map.get(eid, ''),
        })
    return results


def lookup_erp_empcode_map(emp_ids: list) -> dict:
    """Resolve pk_empid -> empcode from HAU ERP for any duty rows missing EmpCode."""
    clean = [str(x).strip() for x in emp_ids if x and str(x).strip()]
    if not clean:
        return {}
    out = {}
    # Chunk to avoid SQL Server 2100 param limit
    for i in range(0, len(clean), 200):
        chunk = clean[i:i + 200]
        ph = ', '.join(f':p{j}' for j in range(len(chunk)))
        params = {f'p{j}': v for j, v in enumerate(chunk)}
        try:
            rows = db.session.execute(
                text(f"SELECT LTRIM(RTRIM(pk_empid)), LTRIM(RTRIM(ISNULL(empcode, ''))) FROM [{ERP_DB}].dbo.SAL_Employee_Mst WHERE pk_empid IN ({ph})"),
                params,
            ).fetchall()
            for r in rows:
                out[r[0]] = r[1]
        except Exception:
            pass
    return out


def dispatch_duty_letters_to_portal(et, duty_rows, sent_by='admin', letter_no='No. COE/ET-1/2025/475-1475', attachment_file=None):
    """
    Publish Invigilator Duty Letters to HAU ERP Employee Portals via PA_Portal_DutyLetter_Dispatch.
    Returns (sent_count, skipped_external_count).
    """
    ensure_portal_dispatch_table()
    internal_rows = [d for d in duty_rows if d.emp_id and str(d.emp_id).strip()]
    skipped = len(duty_rows) - len(internal_rows)
    if not internal_rows:
        return 0, skipped

    missing_codes = [d.emp_id for d in internal_rows if not (d.emp_code and str(d.emp_code).strip())]
    code_map = lookup_erp_empcode_map(missing_codes) if missing_codes else {}

    et_name = et.description if et else ''
    et_date = et.dated.strftime('%d.%m.%Y') if et and et.dated else ''
    et_id = et.id if et else (internal_rows[0].fk_et_id if internal_rows else 0)
    sess_id = et.fk_session_id if et else None

    upsert_sql = text("""
        IF EXISTS (SELECT 1 FROM PA_Portal_DutyLetter_Dispatch WHERE Fk_TrnID = :trn_id)
        BEGIN
            UPDATE PA_Portal_DutyLetter_Dispatch
            SET Fk_ETID = :et_id,
                Fk_SessionID = :sess_id,
                Emp_Id = :emp_id,
                EmpCode = :emp_code,
                StaffName = :staff_name,
                Department = :dept,
                Designation = :desig,
                ContactNo = :contact,
                ExamCenter = :center,
                DutyCategory = :category,
                RoomNo = :room_no,
                ETName = :et_name,
                ETDate = :et_date,
                FromDate = :from_date,
                ToDate = :to_date,
                LetterNo = :letter_no,
                AttachmentFile = COALESCE(:att_file, AttachmentFile),
                SentBy = :sent_by,
                SentAt = GETDATE()
            WHERE Fk_TrnID = :trn_id
        END
        ELSE
        BEGIN
            INSERT INTO PA_Portal_DutyLetter_Dispatch (
                Fk_TrnID, Fk_ETID, Fk_SessionID, Emp_Id, EmpCode, StaffName,
                Department, Designation, ContactNo, ExamCenter, DutyCategory,
                RoomNo, ETName, ETDate, FromDate, ToDate, LetterNo,
                AttachmentFile, SentBy, SentAt, IsAcknowledged
            ) VALUES (
                :trn_id, :et_id, :sess_id, :emp_id, :emp_code, :staff_name,
                :dept, :desig, :contact, :center, :category,
                :room_no, :et_name, :et_date, :from_date, :to_date, :letter_no,
                :att_file, :sent_by, GETDATE(), 0
            )
        END
    """)

    sent = 0
    for d in internal_rows:
        emp_id = str(d.emp_id).strip()
        emp_code = (d.emp_code or '').strip() or code_map.get(emp_id, '')
        if emp_code and not (d.emp_code and d.emp_code.strip()):
            d.emp_code = emp_code
        db.session.execute(upsert_sql, {
            'trn_id': d.id,
            'et_id': et_id,
            'sess_id': sess_id,
            'emp_id': emp_id,
            'emp_code': emp_code,
            'staff_name': (d.staff_name or '')[:250],
            'dept': (d.department or '')[:250],
            'desig': (d.designation or '')[:250],
            'contact': (d.contact_no or '')[:30],
            'center': (d.exam_center.name if getattr(d, 'exam_center', None) else '')[:300],
            'category': (d.category.description if getattr(d, 'category', None) else 'Invigilator')[:200],
            'room_no': (d.room_no or '')[:200],
            'et_name': et_name[:200],
            'et_date': et_date[:30],
            'from_date': (d.from_date or '')[:30],
            'to_date': (d.to_date or '')[:30],
            'letter_no': (letter_no or '')[:120],
            'att_file': attachment_file,
            'sent_by': str(sent_by or 'admin')[:100],
        })
        sent += 1

    db.session.commit()
    return sent, skipped


def get_dispatch_status_map(et_id: int) -> dict:
    """Return {Fk_TrnID: {'sent_at': str, 'is_ack': bool, 'ack_at': str}} for an ET."""
    if not et_id:
        return {}
    ensure_portal_dispatch_table()
    try:
        rows = db.session.execute(
            text("""
                SELECT Fk_TrnID,
                       CONVERT(varchar, SentAt, 103) + ' ' + CONVERT(varchar(5), SentAt, 108) AS sent_at,
                       ISNULL(IsAcknowledged, 0) AS is_ack,
                       CASE WHEN AcknowledgedAt IS NOT NULL
                            THEN CONVERT(varchar, AcknowledgedAt, 103) + ' ' + CONVERT(varchar(5), AcknowledgedAt, 108)
                            ELSE '' END AS ack_at
                FROM PA_Portal_DutyLetter_Dispatch
                WHERE Fk_ETID = :et_id
            """),
            {'et_id': int(et_id)},
        ).mappings().all()
        return {int(r['Fk_TrnID']): dict(r) for r in rows}
    except Exception:
        return {}
