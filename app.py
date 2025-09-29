# app.py
#!/usr/bin/env python3
from __future__ import annotations
from datetime import date
from typing import List, Tuple, Dict, Any
import os
import sqlite3
from contextlib import closing

from flask import (
    Flask, redirect, render_template_string, request, url_for, flash
)

# Optional: Postgres via psycopg
USE_PG = False
PG_CONN = None
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

try:
    if DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://"):
        import psycopg  # psycopg 3
        PG_CONN = psycopg.connect(DATABASE_URL)
        PG_CONN.autocommit = True
        USE_PG = True
except Exception as e:
    # Fallback to SQLite if psycopg/connection not available
    USE_PG = False

app = Flask(__name__)
app.secret_key = os.getenv("APP_SECRET_KEY", "change-this-in-production")
DB_PATH = os.getenv("DB_PATH", "jobapps.db")

STATUS_CHOICES: List[Tuple[str, str]] = [
    ("Applied", "Applied"),
    ("Interview", "Interview"),
    ("Offer", "Offer"),
    ("Rejected", "Rejected"),
    ("On hold", "On hold"),
    ("Ghosted", "Ghosted"),
]
STATUS_CLASSES: Dict[str, str] = {
    "Applied": "secondary",
    "Interview": "info",
    "Offer": "success",
    "Rejected": "danger",
    "On hold": "warning",
    "Ghosted": "dark",
}

ALLOWED_SORT = {"dt": "dt", "company": "company", "title": "title", "status": "status"}
ALLOWED_DIR = {"asc": "ASC", "desc": "DESC"}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS applications (
    id SERIAL PRIMARY KEY,
    dt TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_applications_dt ON applications(dt DESC);
CREATE INDEX IF NOT EXISTS idx_applications_status_dt ON applications(status, dt DESC);
"""

# --------------------- DB Helpers ---------------------
def _sqlite_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def _pg_execute(sql: str, params: tuple | list = ()):
    # Convert SQLite-style '?' to psycopg '%s'
    parts = sql.split("?")
    if len(parts) > 1:
        sql = "%s".join(parts)
    with PG_CONN.cursor() as cur:
        cur.execute(sql, params)
        try:
            rows = cur.fetchall()
        except Exception:
            rows = None
        return rows

def get_db():
    if USE_PG:
        # Return a tiny wrapper that mimics sqlite API we use
        class PgWrapper:
            def execute(self, sql: str, params: tuple | list = ()):
                rows = _pg_execute(sql, params)
                class RowObj(dict):
                    __getattr__ = dict.get
                if rows is None:
                    return self
                # Build sqlite3.Row-like objects
                with PG_CONN.cursor() as cur:
                    # we need column names – re-run as a prepared statement to get description
                    # cheaper approach: use cursor.description saved during last exec
                    pass
                return rows
        # We won’t use row_factory pattern in PG wrapper; instead provide dedicated helpers below.
        return None
    else:
        return _sqlite_conn()

def init_db():
    if USE_PG:
        # Run schema lines individually for PG
        for stmt in [s.strip() for s in SCHEMA_SQL.strip().split(";") if s.strip()]:
            _pg_execute(stmt)
    else:
        with closing(get_db()) as db:
            db.executescript(SCHEMA_SQL)
            db.commit()

# Unified query helpers returning dict-like rows
def query_all(sql: str, params: tuple | list = ()):
    if USE_PG:
        parts = sql.split("?")
        if len(parts) > 1:
            sql = "%s".join(parts)
        with PG_CONN.cursor() as cur:
            cur.execute(sql, params)
            cols = [c[0] for c in cur.description] if cur.description else []
            rows = cur.fetchall()
            return [dict(zip(cols, r)) for r in rows]
    else:
        with closing(get_db()) as db:
            cur = db.execute(sql, params)
            rows = cur.fetchall()
            return [dict(r) for r in rows]

def query_one_val(sql: str, params: tuple | list = ()):
    if USE_PG:
        parts = sql.split("?")
        if len(parts) > 1:
            sql = "%s".join(parts)
        with PG_CONN.cursor() as cur:
            cur.execute(sql, params)
            r = cur.fetchone()
            return r[0] if r else None
    else:
        with closing(get_db()) as db:
            cur = db.execute(sql, params)
            r = cur.fetchone()
            return r[0] if r else None

def exec_sql(sql: str, params: tuple | list = ()):
    if USE_PG:
        _pg_execute(sql, params)
    else:
        with closing(get_db()) as db:
            db.execute(sql, params)
            db.commit()

# --------------------- HTML ---------------------
BASE_HTML = """
<!doctype html>
<html lang="en" data-bs-theme="auto">
  <head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Applications Tracker</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.css" rel="stylesheet">
    <style>
      .app-shell { max-width: 1100px; }
      .card-stat { border: 0; box-shadow: 0 1px 3px rgba(0,0,0,.06); }
      .toolbar { position: sticky; top: 0; z-index: 1020; background: var(--bs-body-bg); padding-top: .5rem; padding-bottom: .75rem; border-bottom: 1px solid var(--bs-border-color); }
      .table thead th { white-space: nowrap; }
      .table tbody tr:hover { background-color: rgba(var(--bs-primary-rgb), .03); }
      .btn-status { margin: .125rem .125rem; }
      .badge-status { font-weight: 600; }
      .text-truncate-320 { max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    </style>
  </head>
  <body>
    <div class="container app-shell py-4">
      <div class="d-flex align-items-center justify-content-between mb-3">
        <h1 class="h4 mb-0 d-flex align-items-center gap-2">
          <i class="bi bi-briefcase-fill"></i> Applications Tracker
        </h1>
        <div class="d-flex gap-2">
          <button class="btn btn-primary" data-bs-toggle="modal" data-bs-target="#addModal">
            <i class="bi bi-plus-lg"></i> Add application
          </button>
        </div>
      </div>

      {% with messages = get_flashed_messages() %}
        {% if messages %}
          <div class="alert alert-info" role="alert">{{ messages[0] }}</div>
        {% endif %}
      {% endwith %}

      <div class="row g-3 mb-3">
        <div class="col-6 col-md-3">
          <div class="card card-stat"><div class="card-body py-3">
            <div class="small text-secondary">All</div>
            <div class="h5 mb-0">{{ counts['All'] }}</div>
          </div></div>
        </div>
        {% for k, v in status_classes.items() %}
        <div class="col-6 col-md-3">
          <div class="card card-stat"><div class="card-body py-3">
            <div class="small text-secondary">{{ k }}</div>
            <div class="h5 mb-0">{{ counts.get(k, 0) }}</div>
          </div></div>
        </div>
        {% endfor %}
      </div>

      <form method="get" class="toolbar rounded-3 mb-3">
        <div class="row g-2 align-items-end">
          <div class="col-md-4">
            <label class="form-label mb-1">Search</label>
            <input type="text" class="form-control" name="q" value="{{ q or '' }}" placeholder="Company or Title">
          </div>
          <div class="col-md-3">
            <label class="form-label mb-1">Status</label>
            <select name="f_status" class="form-select">
              <option value="">All statuses</option>
              {% for v, label in status_choices %}
                <option value="{{ v }}" {% if f_status==v %}selected{% endif %}>{{ label }}</option>
              {% endfor %}
            </select>
          </div>
          <div class="col-md-3">
            <label class="form-label mb-1">Sort</label>
            <div class="d-flex gap-2">
              <select name="sort" class="form-select">
                <option value="dt" {% if sort=='dt' %}selected{% endif %}>Date</option>
                <option value="company" {% if sort=='company' %}selected{% endif %}>Company</option>
                <option value="title" {% if sort=='title' %}selected{% endif %}>Title</option>
                <option value="status" {% if sort=='status' %}selected{% endif %}>Status</option>
              </select>
              <select name="dir" class="form-select" style="max-width:130px">
                <option value="desc" {% if dir=='desc' %}selected{% endif %}>Desc</option>
                <option value="asc" {% if dir=='asc' %}selected{% endif %}>Asc</option>
              </select>
            </div>
          </div>
          <div class="col-md-2 d-flex gap-2">
            <button class="btn btn-outline-primary w-100" type="submit"><i class="bi bi-funnel"></i> Apply</button>
            <a class="btn btn-outline-secondary w-100" href="{{ url_for('home') }}"><i class="bi bi-x-circle"></i> Clear</a>
          </div>
        </div>
      </form>

      <div class="table-responsive">
        <table class="table table-hover align-middle">
          <thead class="table-light">
            <tr>
              <th style="width:60px">#</th>
              <th>Date</th>
              <th>Company</th>
              <th>Title</th>
              <th>Status</th>
              <th class="text-end" style="min-width:380px">Actions</th>
            </tr>
          </thead>
          <tbody>
            {% for row in rows %}
            <tr>
              <td class="text-secondary">{{ loop.index }}</td>
              <td><span class="fw-medium">{{ row.dt }}</span></td>
              <td>{{ row.company }}</td>
              <td class="text-truncate-320">{{ row.title }}</td>
              <td>
                {% set badge = status_classes.get(row.status, 'secondary') %}
                <span class="badge text-bg-{{ badge }} badge-status">{{ row.status }}</span>
              </td>
              <td class="text-end">
                {% for v, label in status_choices %}
                <form method="post" action="{{ url_for('update_status', app_id=row.id) }}" class="d-inline">
                  <input type="hidden" name="status" value="{{ v }}">
                  <button type="submit" class="btn btn-sm btn-status {% if row.status==v %}btn-{{ status_classes.get(v, 'secondary') }}{% else %}btn-outline-{{ status_classes.get(v, 'secondary') }}{% endif %}">
                    {{ label }}
                  </button>
                </form>
                {% endfor %}
                <form method="post" action="{{ url_for('delete', app_id=row.id) }}" class="d-inline" onsubmit="return confirm('Delete?');">
                  <button type="submit" class="btn btn-sm btn-outline-danger btn-status"><i class="bi bi-trash"></i></button>
                </form>
              </td>
            </tr>
            {% else %}
            <tr><td colspan="6" class="text-center text-secondary py-5">No applications yet</td></tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    </div>

    <div class="modal fade" id="addModal" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog">
        <form method="post" action="{{ url_for('add') }}" class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title"><i class="bi bi-plus-lg me-2"></i>Add application</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
          </div>
          <div class="modal-body">
            <div class="row g-3">
              <div class="col-6">
                <label class="form-label">Date</label>
                <input type="date" class="form-control" name="dt" value="{{ today }}" required>
              </div>
              <div class="col-6">
                <label class="form-label">Status</label>
                <select name="status" class="form-select" required>
                  {% for v, label in status_choices %}
                    <option value="{{ v }}">{{ label }}</option>
                  {% endfor %}
                </select>
              </div>
              <div class="col-12">
                <label class="form-label">Company</label>
                <input type="text" class="form-control" name="company" placeholder="Company" required>
              </div>
              <div class="col-12">
                <label class="form-label">Job Title</label>
                <input type="text" class="form-control" name="title" placeholder="Job Title" required>
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-secondary" type="button" data-bs-dismiss="modal">Cancel</button>
            <button class="btn btn-primary" type="submit">Add</button>
          </div>
        </form>
      </div>
    </div>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
  </body>
</html>
"""

# --------------------- Routes ---------------------
@app.route("/")
def home():
    q = request.args.get("q", "").strip()
    f_status = request.args.get("f_status", "").strip()
    sort = request.args.get("sort", "dt").strip().lower()
    sort_col = ALLOWED_SORT.get(sort, "dt")
    dir_in = request.args.get("dir", "desc").strip().lower()
    dir_sql = ALLOWED_DIR.get(dir_in, "DESC")

    where, params = [], []
    if q:
        where.append("(company LIKE ? OR title LIKE ?)")
        like = f"%{q}%"; params.extend([like, like])
    if f_status:
        where.append("status = ?"); params.append(f_status)

    sql = "SELECT id, dt, company, title, status FROM applications"
    if where: sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {sort_col} {dir_sql}, id DESC"

    rows = query_all(sql, params)
    all_count = query_one_val("SELECT COUNT(*) FROM applications") or 0
    counts = {"All": all_count}
    for k in STATUS_CLASSES:
        counts[k] = query_one_val("SELECT COUNT(*) FROM applications WHERE status=?", (k,)) or 0

    return render_template_string(
        BASE_HTML,
        rows=rows,
        today=date.today().isoformat(),
        status_choices=STATUS_CHOICES,
        status_classes=STATUS_CLASSES,
        counts=counts,
        q=q, f_status=f_status, sort=sort, dir=dir_in,
    )

@app.route("/add", methods=["POST"])
def add():
    dt = request.form["dt"].strip()
    company = request.form["company"].strip()
    title = request.form["title"].strip()
    status = request.form["status"].strip()
    if not dt or not company or not title or not status:
        flash("All fields are required.")
        return redirect(url_for("home"))
    exec_sql("INSERT INTO applications (dt, company, title, status) VALUES (?, ?, ?, ?)", (dt, company, title, status))
    flash("Application added.")
    return redirect(url_for("home", **request.args))

@app.route("/update/<int:app_id>", methods=["POST"])
def update_status(app_id: int):
    status = request.form.get("status", "").strip()
    if not status:
        flash("Missing status.")
        return redirect(url_for("home", **request.args))
    exec_sql("UPDATE applications SET status=? WHERE id=?", (status, app_id))
    return redirect(url_for("home", **request.args))

@app.route("/delete/<int:app_id>", methods=["POST"])
def delete(app_id: int):
    exec_sql("DELETE FROM applications WHERE id=?", (app_id,))
    flash("Deleted.")
    return redirect(url_for("home", **request.args))

if __name__ == "__main__":
    init_db()
    port = int(os.getenv("PORT", "8080"))  # Cloud Run uses PORT
    app.run(host="0.0.0.0", port=port)

