import os
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
ADMIN_PIN = os.environ.get("ADMIN_PIN", "1234")


def db_path():
    data_dir = os.environ.get("DATA_DIR", ".")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "reservations.db")


def get_conn():
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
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


def public_summary(conn):
    rows = conn.execute(
        "SELECT visit_date, visit_time, status FROM reservations ORDER BY visit_date ASC, visit_time ASC, id ASC"
    ).fetchall()
    booked = {}
    for r in rows:
        if r["status"] in ("pending", "approved"):
            d = r["visit_date"]
            booked.setdefault(d, [])
            if r["visit_time"] not in booked[d]:
                booked[d].append(r["visit_time"])
    return {"booked_slots": booked}


def row_to_dict(r):
    return {
        "id": r["id"],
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


def check_admin():
    return request.headers.get("X-Admin-Pin", "") == ADMIN_PIN


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/summary")
def summary():
    with get_conn() as conn:
        return jsonify(public_summary(conn))


@app.post("/api/reservations")
def create_reservation():
    data = request.get_json(silent=True) or {}
    visitor_name = str(data.get("visitor_name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    student_info = str(data.get("student_info", "")).strip()
    visit_date = str(data.get("visit_date", "")).strip()
    visit_time = str(data.get("visit_time", "")).strip()
    purpose = str(data.get("purpose", "")).strip()
    note = str(data.get("note", "")).strip()

    if not visitor_name or not phone or not visit_date or not visit_time or not purpose:
        return jsonify(error="방문자 이름, 연락처, 방문날짜, 방문시간, 방문목적을 모두 입력해 주세요."), 400

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO reservations
            (visitor_name, phone, student_info, visit_date, visit_time, purpose, note, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (visitor_name, phone, student_info, visit_date, visit_time, purpose, note, now_str),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM reservations WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(reservation=row_to_dict(row)), 201


@app.get("/api/admin/reservations")
def admin_list():
    if not check_admin():
        return jsonify(error="교무실 비밀번호가 맞지 않습니다."), 403
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM reservations ORDER BY visit_date ASC, visit_time ASC, id DESC"
        ).fetchall()
        return jsonify(reservations=[row_to_dict(r) for r in rows])


@app.patch("/api/admin/reservations/<int:res_id>")
def admin_update(res_id):
    if not check_admin():
        return jsonify(error="교무실 비밀번호가 맞지 않습니다."), 403
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip()
    if new_status not in ("pending", "approved", "completed", "cancelled"):
        return jsonify(error="올바르지 않은 상태입니다."), 400
    with get_conn() as conn:
        conn.execute("UPDATE reservations SET status = ? WHERE id = ?", (new_status, res_id))
        conn.commit()
        return jsonify(ok=True)


@app.delete("/api/admin/reservations/<int:res_id>")
def admin_delete(res_id):
    if not check_admin():
        return jsonify(error="교무실 비밀번호가 맞지 않습니다."), 403
    with get_conn() as conn:
        conn.execute("DELETE FROM reservations WHERE id = ?", (res_id,))
        conn.commit()
        return jsonify(ok=True)
