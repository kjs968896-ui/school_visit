import hashlib
import os
import re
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
            pin_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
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


def norm_code(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", str(raw or "").strip().lower())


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


@app.post("/api/schools")
def create_school():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    code = norm_code(data.get("code", ""))
    pin = str(data.get("pin", "")).strip()

    if not name or len(code) < 3 or len(pin) < 4:
        return jsonify(error="학교 이름, 학교 코드(영문·숫자 3자 이상), 관리자 비밀번호(4자 이상)를 입력해 주세요."), 400

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        exists = conn.execute("SELECT code FROM schools WHERE code = ?", (code,)).fetchone()
        if exists:
            return jsonify(error="이미 사용 중인 학교 코드예요. 다른 코드를 입력해 주세요."), 409
        conn.execute(
            "INSERT INTO schools (code, name, pin_hash, created_at) VALUES (?, ?, ?, ?)",
            (code, name, hash_pin(pin), now_str),
        )
        conn.commit()
    return jsonify(school={"code": code, "name": name}), 201


@app.get("/api/schools/<code>")
def get_school(code):
    c = norm_code(code)
    with get_conn() as conn:
        school = conn.execute("SELECT code, name FROM schools WHERE code = ?", (c,)).fetchone()
        if not school:
            return jsonify(error="등록되지 않은 학교 코드예요."), 404
        rows = conn.execute(
            "SELECT visit_date, visit_time, status FROM reservations WHERE school_code = ?",
            (c,),
        ).fetchall()
        booked = {}
        for r in rows:
            if r["status"] in ("pending", "approved"):
                d = r["visit_date"]
                booked.setdefault(d, [])
                if r["visit_time"] not in booked[d]:
                    booked[d].append(r["visit_time"])
        return jsonify(school={"code": school["code"], "name": school["name"]}, booked_slots=booked)


@app.post("/api/reservations")
def create_reservation():
    data = request.get_json(silent=True) or {}
    code = norm_code(data.get("school_code", ""))
    visitor_name = str(data.get("visitor_name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    student_info = str(data.get("student_info", "")).strip()
    visit_date = str(data.get("visit_date", "")).strip()
    visit_time = str(data.get("visit_time", "")).strip()
    purpose = str(data.get("purpose", "")).strip()
    note = str(data.get("note", "")).strip()

    if not code or not visitor_name or not phone or not visit_date or not visit_time or not purpose:
        return jsonify(error="학교 코드와 방문 정보를 모두 입력해 주세요."), 400

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        school = conn.execute("SELECT code FROM schools WHERE code = ?", (code,)).fetchone()
        if not school:
            return jsonify(error="등록되지 않은 학교 코드예요. 먼저 학교 코드를 확인해 주세요."), 404
        cur = conn.execute(
            """
            INSERT INTO reservations
            (school_code, visitor_name, phone, student_info, visit_date, visit_time, purpose, note, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (code, visitor_name, phone, student_info, visit_date, visit_time, purpose, note, now_str),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM reservations WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(reservation=row_to_dict(row)), 201


def verify_school_admin(conn, code: str, pin: str):
    c = norm_code(code)
    school = conn.execute("SELECT code, name, pin_hash FROM schools WHERE code = ?", (c,)).fetchone()
    if not school:
        return None, "등록되지 않은 학교 코드예요."
    if school["pin_hash"] != hash_pin(pin or ""):
        return None, "관리자 비밀번호가 맞지 않습니다."
    return school, None


@app.get("/api/admin/reservations")
def admin_list():
    code = request.headers.get("X-School-Code", "")
    pin = request.headers.get("X-Admin-Pin", "")
    with get_conn() as conn:
        school, err = verify_school_admin(conn, code, pin)
        if err:
            return jsonify(error=err), 403
        rows = conn.execute(
            "SELECT * FROM reservations WHERE school_code = ? ORDER BY visit_date ASC, visit_time ASC, id DESC",
            (school["code"],),
        ).fetchall()
        return jsonify(school={"code": school["code"], "name": school["name"]}, reservations=[row_to_dict(r) for r in rows])


@app.patch("/api/admin/reservations/<int:res_id>")
def admin_update(res_id):
    code = request.headers.get("X-School-Code", "")
    pin = request.headers.get("X-Admin-Pin", "")
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip()
    if new_status not in ("pending", "approved", "completed", "cancelled"):
        return jsonify(error="올바르지 않은 상태입니다."), 400
    with get_conn() as conn:
        school, err = verify_school_admin(conn, code, pin)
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
    code = request.headers.get("X-School-Code", "")
    pin = request.headers.get("X-Admin-Pin", "")
    with get_conn() as conn:
        school, err = verify_school_admin(conn, code, pin)
        if err:
            return jsonify(error=err), 403
        conn.execute("DELETE FROM reservations WHERE id = ? AND school_code = ?", (res_id, school["code"]))
        conn.commit()
        return jsonify(ok=True)
