from app import create_app, db

app = create_app()

with app.app_context():
    try:
        # Adiciona a coluna is_division_class se não existir
        db.engine.execute("""
            ALTER TABLE scheduled_class 
            ADD COLUMN is_division_class BOOLEAN DEFAULT FALSE
        """)
        print("Coluna is_division_class adicionada com sucesso!")
    except Exception as e:
        print(f"Erro ao adicionar coluna: {e}")
        print("A coluna pode já existir ou haver outro problema.")
