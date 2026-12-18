import hashlib
import os
import secrets
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, render_template, request, send_from_directory

app = Flask(__name__)


def db_path():
    data_dir = os.environ.get("DATA_DIR", ".")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "reservations.db")


def hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.encode("utf-8")).hexdigest()


def get_conn():
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schools (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            region TEXT DEFAULT '',
            pin_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    # Migrate older schema if region column is missing
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(schools)").fetchall()]
    if "region" not in cols:
        conn.execute("ALTER TABLE schools ADD COLUMN region TEXT DEFAULT ''")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_code TEXT NOT NULL,
            visitor_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            student_info TEXT DEFAULT '',
            visit_date TEXT NOT NULL,
            visit_time TEXT NOT NULL,
            purpose TEXT NOT NULL,
            note TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def row_to_dict(r):
    return {
        "id": r["id"],
        "school_code": r["school_code"],
        "visitor_name": r["visitor_name"],
        "phone": r["phone"],
        "student_info": r["student_info"],
        "visit_date": r["visit_date"],
        "visit_time": r["visit_time"],
        "purpose": r["purpose"],
        "note": r["note"],
        "status": r["status"],
        "created_at": r["created_at"],
    }


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/privacy")
def privacy():
    return render_template("privacy.html")


@app.get("/manifest.json")
def manifest():
    return send_from_directory("static", "manifest.json", mimetype="application/manifest+json")


@app.get("/api/schools")
def list_schools():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT code, name, region FROM schools ORDER BY name ASC"
        ).fetchall()
        return jsonify(
            schools=[{"id": r["code"], "name": r["name"], "region": r["region"] or ""} for r in rows]
        )


@app.post("/api/schools")
def create_school():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    region = str(data.get("region", "")).strip()
    pin = str(data.get("pin", "")).strip()

    if not name or len(pin) < 4:
        return jsonify(error="학교 이름과 관리자 비밀번호(4자 이상)를 입력해 주세요."), 400

    school_id = "s_" + secrets.token_hex(4)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        exists = conn.execute(
            "SELECT code FROM schools WHERE REPLACE(name, ' ', '') = REPLACE(?, ' ', '')",
            (name,),
        ).fetchone()
        if exists:
            return jsonify(error="이미 등록된 학교예요. (방문 예약 목록에서 바로 선택할 수 있어요)"), 409
        conn.execute(
            "INSERT INTO schools (code, name, region, pin_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (school_id, name, region, hash_pin(pin), now_str),
        )
        conn.commit()
    return jsonify(school={"id": school_id, "name": name, "region": region}), 201


@app.get("/api/schools/<school_id>")
def get_school(school_id):
    with get_conn() as conn:
        school = conn.execute(
            "SELECT code, name, region FROM schools WHERE code = ?", (school_id,)
        ).fetchone()
        if not school:
            return jsonify(error="학교를 찾을 수 없어요."), 404
        rows = conn.execute(
            "SELECT visit_date, visit_time, status FROM reservations WHERE school_code = ?",
            (school_id,),
        ).fetchall()
        booked = {}
        for r in rows:
            if r["status"] in ("pending", "approved"):
                d = r["visit_date"]
                booked.setdefault(d, [])
                if r["visit_time"] not in booked[d]:
                    booked[d].append(r["visit_time"])
        return jsonify(
            school={"id": school["code"], "name": school["name"], "region": school["region"] or ""},
            booked_slots=booked,
        )


@app.post("/api/reservations")
def create_reservation():
    data = request.get_json(silent=True) or {}
    school_id = str(data.get("school_id", "")).strip()
    visitor_name = str(data.get("visitor_name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    student_info = str(data.get("student_info", "")).strip()
    visit_date = str(data.get("visit_date", "")).strip()
    visit_time = str(data.get("visit_time", "")).strip()
    purpose = str(data.get("purpose", "")).strip()
    note = str(data.get("note", "")).strip()

    if not school_id or not visitor_name or not phone or not visit_date or not visit_time or not purpose:
        return jsonify(error="방문할 학교와 필수 정보를 모두 입력해 주세요."), 400

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        school = conn.execute("SELECT code FROM schools WHERE code = ?", (school_id,)).fetchone()
        if not school:
            return jsonify(error="선택한 학교를 찾을 수 없어요."), 404
        cur = conn.execute(
            """
            INSERT INTO reservations
            (school_code, visitor_name, phone, student_info, visit_date, visit_time, purpose, note, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (school_id, visitor_name, phone, student_info, visit_date, visit_time, purpose, note, now_str),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM reservations WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(reservation=row_to_dict(row)), 201


def verify_school_admin(conn, school_id: str, pin: str):
    school = conn.execute(
        "SELECT code, name, region, pin_hash FROM schools WHERE code = ?", (school_id,)
    ).fetchone()
    if not school:
        return None, "학교를 선택해 주세요."
    if school["pin_hash"] != hash_pin(pin or ""):
        return None, "관리자 비밀번호가 맞지 않습니다."
    return school, None


@app.get("/api/admin/reservations")
def admin_list():
    school_id = request.headers.get("X-School-Id", "")
    pin = request.headers.get("X-Admin-Pin", "")
    with get_conn() as conn:
        school, err = verify_school_admin(conn, school_id, pin)
        if err:
            return jsonify(error=err), 403
        rows = conn.execute(
            "SELECT * FROM reservations WHERE school_code = ? ORDER BY visit_date ASC, visit_time ASC, id DESC",
            (school["code"],),
        ).fetchall()
        return jsonify(
            school={"id": school["code"], "name": school["name"], "region": school["region"] or ""},
            reservations=[row_to_dict(r) for r in rows],
        )


@app.patch("/api/admin/reservations/<int:res_id>")
def admin_update(res_id):
    school_id = request.headers.get("X-School-Id", "")
    pin = request.headers.get("X-Admin-Pin", "")
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip()
    if new_status not in ("pending", "approved", "completed", "cancelled"):
        return jsonify(error="올바르지 않은 상태입니다."), 400
    with get_conn() as conn:
        school, err = verify_school_admin(conn, school_id, pin)
        if err:
            return jsonify(error=err), 403
        conn.execute(
            "UPDATE reservations SET status = ? WHERE id = ? AND school_code = ?",
            (new_status, res_id, school["code"]),
        )
        conn.commit()
        return jsonify(ok=True)


@app.delete("/api/admin/reservations/<int:res_id>")
def admin_delete(res_id):
    school_id = request.headers.get("X-School-Id", "")
    pin = request.headers.get("X-Admin-Pin", "")
    with get_conn() as conn:
        school, err = verify_school_admin(conn, school_id, pin)
        if err:
            return jsonify(error=err), 403
        conn.execute("DELETE FROM reservations WHERE id = ? AND school_code = ?", (res_id, school["code"]))
        conn.commit()
        return jsonify(ok=True)


@app.delete("/api/admin/school")
def admin_delete_school():
    school_id = request.headers.get("X-School-Id", "")
    pin = request.headers.get("X-Admin-Pin", "")
    with get_conn() as conn:
        school, err = verify_school_admin(conn, school_id, pin)
        if err:
            return jsonify(error=err), 403
        conn.execute("DELETE FROM reservations WHERE school_code = ?", (school["code"],))
        conn.execute("DELETE FROM schools WHERE code = ?", (school["code"],))
        conn.commit()
        return jsonify(ok=True)
