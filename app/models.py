from app import db, login
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin

@login.user_loader
def load_user(id):
    return User.query.get(int(id))

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), index=True, unique=True, nullable=False)
    email = db.Column(db.String(120), index=True, unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(10), default='user', nullable=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False, index=True)
    availabilities = db.relationship('Availability', backref='teacher', lazy='dynamic', cascade="all, delete-orphan")
    offerings = db.relationship('ClassOffering', backref='teacher', lazy='dynamic', cascade="all, delete-orphan")

class Availability(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey('teacher.id'), nullable=False, index=True)
    day_of_week = db.Column(db.String(10), nullable=False)
    shift = db.Column(db.String(10), nullable=False)
    period = db.Column(db.String(10), nullable=False)
    __table_args__ = (db.UniqueConstraint('teacher_id', 'day_of_week', 'shift', 'period', name='uq_availability_teacher_slot'),)

class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), unique=True, nullable=False, index=True)
    offerings = db.relationship('ClassOffering', backref='subject', lazy='dynamic', cascade="all, delete-orphan")

class SchoolClass(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, index=True)
    code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    shift = db.Column(db.String(50), nullable=False)
    offerings = db.relationship('ClassOffering', backref='school_class', lazy='dynamic', cascade="all, delete-orphan")

class ClassOffering(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    school_class_id = db.Column(db.Integer, db.ForeignKey('school_class.id'), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey('subject.id'), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey('teacher.id'), nullable=False, index=True)
    num_periods = db.Column(db.Integer, nullable=False, default=0)
    pairing_id = db.Column(db.String(36), nullable=True, index=True)
    subgroup_type = db.Column(db.String(20), nullable=True)

class ScheduledClass(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    school_class_id = db.Column(db.Integer, db.ForeignKey('school_class.id'), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey('subject.id'), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey('teacher.id'), nullable=False, index=True)
    day_of_week = db.Column(db.String(10), nullable=False)
    shift = db.Column(db.String(10), nullable=False)
    period = db.Column(db.String(10), nullable=False)
    pairing_id = db.Column(db.String(36), nullable=True, index=True)
    subgroup_type = db.Column(db.String(20), nullable=True)

    school_class = db.relationship('SchoolClass', backref='scheduled_classes')
    subject = db.relationship('Subject')
    teacher = db.relationship('Teacher')

    __table_args__ = (
        db.UniqueConstraint('teacher_id', 'day_of_week', 'shift', 'period', name='uq_teacher_slot'),
    )

    # V-- Ensure this method is correctly defined here --V
    def to_dict(self):
        return {
            'id': self.id,
            'subject': self.subject.name,
            'teacher': self.teacher.name,
            'class': self.school_class.name,
            'class_id': self.school_class_id,
            'teacher_id': self.teacher_id
        }