import logging
import time
from datetime import date, datetime

import bcrypt
from flask import Flask, render_template, request, redirect, url_for, flash, Response
from flask_login import (
    LoginManager,
    login_required,
    login_user,
    logout_user,
    current_user,
)
from flask_sqlalchemy import SQLAlchemy
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from pythonjsonlogger import jsonlogger

from config import Config
from models import db, User, Student, Course, Enrollment, Attendance

# ── Logging ────────────────────────────────────────────────────────────────────

handler = logging.StreamHandler()
handler.setFormatter(jsonlogger.JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
logging.getLogger().setLevel(logging.INFO)
logging.getLogger().addHandler(handler)
logger = logging.getLogger(__name__)

# ── Prometheus metrics ─────────────────────────────────────────────────────────

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["endpoint"],
)

# ── App setup ──────────────────────────────────────────────────────────────────

app = Flask(__name__)
app.config.from_object(Config)

db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# ── Request instrumentation ────────────────────────────────────────────────────

@app.before_request
def _start_timer():
    request._start_time = time.monotonic()


@app.after_request
def _record_metrics(response):
    endpoint = request.endpoint or "unknown"
    latency = time.monotonic() - getattr(request, "_start_time", time.monotonic())
    REQUEST_COUNT.labels(
        method=request.method,
        endpoint=endpoint,
        status=response.status_code,
    ).inc()
    REQUEST_LATENCY.labels(endpoint=endpoint).observe(latency)
    logger.info(
        "request",
        extra={
            "method": request.method,
            "path": request.path,
            "status": response.status_code,
            "duration_ms": round(latency * 1000, 2),
            "user": current_user.username if current_user.is_authenticated else None,
        },
    )
    return response


# ── Metrics endpoint ───────────────────────────────────────────────────────────

@app.route("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


# ── Auth ───────────────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"].encode("utf-8")
        user = User.query.filter_by(username=username).first()

        if user and bcrypt.checkpw(password, user.password_hash):
            login_user(user, remember=request.form.get("remember") == "on")
            logger.info("login_success", extra={"username": username})
            return redirect(request.args.get("next") or url_for("dashboard"))

        logger.warning("login_failed", extra={"username": username})
        flash("Invalid username or password.", "danger")

    return render_template("auth/login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logger.info("logout", extra={"username": current_user.username})
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


# ── Dashboard ──────────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def dashboard():
    stats = {
        "students": Student.query.count(),
        "courses": Course.query.count(),
        "sessions": db.session.query(Attendance.date, Attendance.course_id)
            .distinct().count(),
        "today": date.today().strftime("%B %d, %Y"),
    }
    recent = (
        Attendance.query
        .order_by(Attendance.date.desc(), Attendance.id.desc())
        .limit(10)
        .all()
    )
    return render_template("dashboard.html", stats=stats, recent=recent)


# ── Students ───────────────────────────────────────────────────────────────────

@app.route("/students", methods=["GET", "POST"])
@login_required
def students():
    if request.method == "POST":
        sid = request.form["student_id"].strip()
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()

        if Student.query.filter_by(student_id=sid).first():
            flash(f"Student ID '{sid}' already exists.", "danger")
        elif Student.query.filter_by(email=email).first():
            flash(f"Email '{email}' already registered.", "danger")
        else:
            db.session.add(Student(student_id=sid, name=name, email=email))
            db.session.commit()
            logger.info("student_added", extra={"student_id": sid, "name": name})
            flash(f"Student '{name}' added.", "success")
        return redirect(url_for("students"))

    all_students = Student.query.order_by(Student.name).all()
    return render_template("students/index.html", students=all_students)


@app.route("/students/<int:student_id>")
@login_required
def student_detail(student_id):
    student = Student.query.get_or_404(student_id)
    enrollments = (
        Enrollment.query
        .filter_by(student_id=student_id)
        .join(Course)
        .order_by(Course.name)
        .all()
    )
    records = (
        Attendance.query
        .filter_by(student_id=student_id)
        .order_by(Attendance.date.desc())
        .all()
    )
    return render_template(
        "students/detail.html",
        student=student,
        enrollments=enrollments,
        records=records,
    )


@app.route("/students/<int:student_id>/delete", methods=["POST"])
@login_required
def delete_student(student_id):
    student = Student.query.get_or_404(student_id)
    db.session.delete(student)
    db.session.commit()
    logger.info("student_deleted", extra={"student_id": student.student_id})
    flash(f"Student '{student.name}' removed.", "success")
    return redirect(url_for("students"))


# ── Courses ────────────────────────────────────────────────────────────────────

@app.route("/courses", methods=["GET", "POST"])
@login_required
def courses():
    if request.method == "POST":
        code = request.form["code"].strip().upper()
        name = request.form["name"].strip()
        instructor = request.form["instructor"].strip()

        if Course.query.filter_by(code=code).first():
            flash(f"Course code '{code}' already exists.", "danger")
        else:
            db.session.add(Course(code=code, name=name, instructor=instructor))
            db.session.commit()
            logger.info("course_added", extra={"code": code, "name": name})
            flash(f"Course '{name}' added.", "success")
        return redirect(url_for("courses"))

    all_courses = Course.query.order_by(Course.code).all()
    return render_template("courses/index.html", courses=all_courses)


@app.route("/courses/<int:course_id>", methods=["GET", "POST"])
@login_required
def course_detail(course_id):
    course = Course.query.get_or_404(course_id)

    if request.method == "POST":
        action = request.form.get("action")

        if action == "enroll":
            sid = request.form["student_id"]
            student = Student.query.get(sid)
            if not student:
                flash("Student not found.", "danger")
            elif Enrollment.query.filter_by(student_id=sid, course_id=course_id).first():
                flash(f"{student.name} is already enrolled.", "warning")
            else:
                db.session.add(Enrollment(student_id=sid, course_id=course_id))
                db.session.commit()
                flash(f"{student.name} enrolled.", "success")

        elif action == "unenroll":
            sid = request.form["student_id"]
            enrollment = Enrollment.query.filter_by(student_id=sid, course_id=course_id).first()
            if enrollment:
                db.session.delete(enrollment)
                db.session.commit()
                flash("Student unenrolled.", "success")

        return redirect(url_for("course_detail", course_id=course_id))

    enrollments = (
        Enrollment.query
        .filter_by(course_id=course_id)
        .join(Student)
        .order_by(Student.name)
        .all()
    )
    enrolled_ids = {e.student_id for e in enrollments}
    available_students = Student.query.filter(
        ~Student.id.in_(enrolled_ids)
    ).order_by(Student.name).all()

    sessions = (
        db.session.query(Attendance.date)
        .filter_by(course_id=course_id)
        .distinct()
        .order_by(Attendance.date.desc())
        .all()
    )
    sessions = [s[0] for s in sessions]

    return render_template(
        "courses/detail.html",
        course=course,
        enrollments=enrollments,
        available_students=available_students,
        sessions=sessions,
    )


@app.route("/courses/<int:course_id>/delete", methods=["POST"])
@login_required
def delete_course(course_id):
    course = Course.query.get_or_404(course_id)
    db.session.delete(course)
    db.session.commit()
    logger.info("course_deleted", extra={"code": course.code})
    flash(f"Course '{course.name}' removed.", "success")
    return redirect(url_for("courses"))


# ── Attendance ─────────────────────────────────────────────────────────────────

@app.route("/attendance/mark/<int:course_id>", methods=["GET", "POST"])
@login_required
def mark_attendance(course_id):
    course = Course.query.get_or_404(course_id)
    enrollments = (
        Enrollment.query
        .filter_by(course_id=course_id)
        .join(Student)
        .order_by(Student.name)
        .all()
    )

    if request.method == "POST":
        session_date_str = request.form.get("session_date")
        try:
            session_date = datetime.strptime(session_date_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            flash("Invalid date.", "danger")
            return redirect(url_for("mark_attendance", course_id=course_id))

        saved = 0
        for enrollment in enrollments:
            sid = enrollment.student_id
            status = request.form.get(f"status_{sid}", "absent")
            notes = request.form.get(f"notes_{sid}", "").strip()

            existing = Attendance.query.filter_by(
                student_id=sid, course_id=course_id, date=session_date
            ).first()

            if existing:
                existing.status = status
                existing.notes = notes or None
            else:
                db.session.add(Attendance(
                    student_id=sid,
                    course_id=course_id,
                    date=session_date,
                    status=status,
                    notes=notes or None,
                ))
            saved += 1

        db.session.commit()
        logger.info(
            "attendance_saved",
            extra={"course": course.code, "date": str(session_date), "count": saved},
        )
        flash(f"Attendance saved for {saved} student(s) on {session_date}.", "success")
        return redirect(url_for("course_detail", course_id=course_id))

    today = date.today().isoformat()
    return render_template(
        "attendance/mark.html",
        course=course,
        enrollments=enrollments,
        today=today,
    )


@app.route("/attendance/report")
@login_required
def attendance_report():
    course_id = request.args.get("course_id", type=int)
    student_id = request.args.get("student_id", type=int)
    from_date = request.args.get("from_date")
    to_date = request.args.get("to_date")

    query = Attendance.query
    if course_id:
        query = query.filter_by(course_id=course_id)
    if student_id:
        query = query.filter_by(student_id=student_id)
    if from_date:
        try:
            query = query.filter(Attendance.date >= datetime.strptime(from_date, "%Y-%m-%d").date())
        except ValueError:
            pass
    if to_date:
        try:
            query = query.filter(Attendance.date <= datetime.strptime(to_date, "%Y-%m-%d").date())
        except ValueError:
            pass

    records = query.order_by(Attendance.date.desc(), Attendance.student_id).all()
    all_courses = Course.query.order_by(Course.code).all()
    all_students = Student.query.order_by(Student.name).all()

    total = len(records)
    present = sum(1 for r in records if r.status == "present")
    late = sum(1 for r in records if r.status == "late")
    absent = sum(1 for r in records if r.status == "absent")

    return render_template(
        "attendance/report.html",
        records=records,
        all_courses=all_courses,
        all_students=all_students,
        filters={
            "course_id": course_id,
            "student_id": student_id,
            "from_date": from_date,
            "to_date": to_date,
        },
        summary={"total": total, "present": present, "late": late, "absent": absent},
    )


# ── DB init & admin seed ───────────────────────────────────────────────────────

def create_tables():
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(username="admin").first():
            hashed = bcrypt.hashpw(b"admin", bcrypt.gensalt())
            db.session.add(User(
                username="admin",
                email="admin@example.com",
                password_hash=hashed,
                role="admin",
            ))
            db.session.commit()
            logger.info("seed_admin_created")


if __name__ == "__main__":
    create_tables()
    app.run(debug=True)
