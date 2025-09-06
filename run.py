from app import create_app

app = create_app()

if __name__ == '__main__':
    # threaded=False é recomendado para garantir que não haja conflitos
    # durante operações longas e síncronas.
    app.run(debug=True, threaded=False)