# app/__init__.py

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
import logging

db = SQLAlchemy()
login = LoginManager()
login.login_view = 'auth.login'
login.login_message = 'Por favor, faça login para acessar esta página.'
login.login_message_category = 'warning'

def create_app():
    # O instance_relative_config=True diz ao Flask para procurar a pasta 'instance'
    app = Flask(__name__, instance_relative_config=True)

    # 1. Carrega a configuração padrão do arquivo config.py principal
    app.config.from_object('config.Config')

    # 2. Carrega e sobrescreve com a configuração secreta do arquivo instance/config.py
    #    Se este arquivo não existir, o programa dará um erro, o que é mais seguro.
    app.config.from_pyfile('config.py')

    logging.basicConfig(level=logging.INFO)

    db.init_app(app)
    login.init_app(app)

    # Blueprints
    from app.routes import bp as main_bp
    app.register_blueprint(main_bp)

    from app.auth import bp as auth_bp
    app.register_blueprint(auth_bp)

    @app.cli.command("init-db")
    def init_db_command():
        """Apaga e recria as tabelas do banco de dados."""
        db.drop_all()
        db.create_all()
        print("Banco de dados inicializado com sucesso.")

    return app