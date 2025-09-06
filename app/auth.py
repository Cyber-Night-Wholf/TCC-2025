from flask import Blueprint, render_template, redirect, url_for, flash, request
from app import db
from app.models import User
from flask_login import login_user, logout_user, current_user, login_required
from werkzeug.urls import url_parse

bp = Blueprint('auth', __name__)

@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        remember = request.form.get('remember_me') is not None
        user = User.query.filter_by(email=email).first()
        if user is None or not user.check_password(password):
            flash('Email ou senha inválidos.', 'danger')
            return redirect(url_for('auth.login'))
        login_user(user, remember=remember)
        next_page = request.args.get('next')
        if not next_page or url_parse(next_page).netloc != '':
            next_page = url_for('main.index')
        return redirect(next_page)
    registration_open = (User.query.count() == 0)
    return render_template('login.html', title='Login', registration_open=registration_open)

@bp.route('/register', methods=['GET', 'POST'])
def register():
    if User.query.count() > 0 and (not current_user.is_authenticated or current_user.role != 'admin'):
        flash('Registro desabilitado.', 'warning')
        return redirect(url_for('auth.login'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        if not username or not email or not password:
            flash('Preencha todos os campos.', 'danger')
        elif User.query.filter_by(email=email).first():
            flash('Este e-mail já está em uso.', 'danger')
        else:
            # O primeiro usuário é sempre admin.
            role = 'admin' if User.query.count() == 0 else 'user'
            user = User(username=username, email=email, role=role)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash('Usuário registrado com sucesso!', 'success')
            if User.query.count() == 1:
                login_user(user) # Loga o primeiro admin automaticamente
            return redirect(url_for('main.index'))
    return render_template('register.html', title='Registrar Administrador')

@bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Você foi desconectado com sucesso.', 'success')
    return redirect(url_for('auth.login'))