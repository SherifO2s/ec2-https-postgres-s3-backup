from datetime import date
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.LargeBinary, nullable=False)
    role = db.Column(db.String(20), nullable=False, default="teacher")  # admin / teacher
    created_at = db.Column(db.Date, default=date.today)

    def __repr__(self):
        return f"<User {self.username}>"


class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    created_at = db.Column(db.Date, default=date.today)

    enrollments = db.relationship("Enrollment", back_populates="student", cascade="all, delete-orphan")
    attendance_records = db.relationship("Attendance", back_populates="student", cascade="all, delete-orphan")

    def attendance_rate(self, course_id=None):
        query = Attendance.query.filter_by(student_id=self.id)
        if course_id:
            query = query.filter_by(course_id=course_id)
        total = query.count()
        if total == 0:
            return None
        present = query.filter(Attendance.status.in_(["present", "late"])).count()
        return round((present / total) * 100, 1)

    def __repr__(self):
        return f"<Student {self.student_id} {self.name}>"


class Course(db.Model):
    __tablename__ = "courses"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    instructor = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.Date, default=date.today)

    enrollments = db.relationship("Enrollment", back_populates="course", cascade="all, delete-orphan")
    attendance_records = db.relationship("Attendance", back_populates="course", cascade="all, delete-orphan")

    @property
    def enrolled_count(self):
        return len(self.enrollments)

    def __repr__(self):
        return f"<Course {self.code} {self.name}>"


class Enrollment(db.Model):
    __tablename__ = "enrollments"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    enrolled_at = db.Column(db.Date, default=date.today)

    __table_args__ = (db.UniqueConstraint("student_id", "course_id"),)

    student = db.relationship("Student", back_populates="enrollments")
    course = db.relationship("Course", back_populates="enrollments")


class Attendance(db.Model):
    __tablename__ = "attendance"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(10), nullable=False)  # present / absent / late
    notes = db.Column(db.String(255))

    __table_args__ = (db.UniqueConstraint("student_id", "course_id", "date"),)

    student = db.relationship("Student", back_populates="attendance_records")
    course = db.relationship("Course", back_populates="attendance_records")
