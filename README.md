# Scheduler - Sistema de Geração de Horários

Esta é uma versão refatorada da aplicação, utilizando tarefas em background com Celery e Redis para garantir que o servidor não trave durante operações longas como a geração de horários.

### Pré-requisitos

1.  **Python 3.8+**
2.  **Redis**: É um banco de dados em memória usado pelo Celery para gerenciar a fila de tarefas.
    * **Windows**: [Instruções para instalar via WSL2](https://redis.io/docs/getting-started/installation/install-redis-on-windows/)
    * **Linux (Ubuntu/Debian)**: `sudo apt-get install redis-server`
    * **macOS**: `brew install redis`

### Passos para Configuração

1.  **Crie e Ative um Ambiente Virtual:**
    ```bash
    python -m venv venv
    source venv/bin/activate  # Linux/macOS
    # venv\Scripts\activate   # Windows
    ```

2.  **Instale as Dependências:**
    Crie um arquivo `requirements.txt` com o conteúdo fornecido e execute:
    ```bash
    pip install -r requirements.txt
    ```

3.  **Configure as Variáveis de Ambiente:**
    O sistema agora exige variáveis de ambiente para segurança. Crie um arquivo chamado `.env` na raiz do projeto.

    **NÃO ENVIE ESTE ARQUIVO PARA O GITHUB OU QUALQUER REPOSITÓRIO PÚBLICO.**

    ```ini
    # Arquivo .env

    # Chave secreta para segurança da sessão Flask
    SECRET_KEY='uma-chave-secreta-bem-longa-e-aleatoria-aqui'

    # URI de conexão com seu banco de dados MySQL
    DB_URI='mysql+mysqlconnector://usuario:senha@host:3306/nome_do_banco?charset=utf8mb4'

    # URI do Redis (geralmente não precisa mudar se estiver rodando localmente)
    CELERY_BROKER_URL='redis://localhost:6379/0'
    ```
    Para carregar essas variáveis automaticamente, a dependência `python-dotenv` foi adicionada.

4.  **Inicialize o Banco de Dados (se for a primeira vez):**
    ```bash
    flask init-db
    ```

### Como Executar a Aplicação

Você precisa de **dois terminais separados** (ambos com o ambiente virtual ativado).

1.  **Terminal 1: Iniciar o Worker do Celery:**
    Este processo ficará observando a fila de tarefas e executará a geração de horários.
    ```bash
    celery -A run.celery_app worker --loglevel=info
    ```

2.  **Terminal 2: Iniciar o Servidor Flask:**
    Este é o servidor web normal que você acessa pelo navegador.
    ```bash
    flask run
    ```

Agora, acesse `http://127.0.0.1:5000` no seu navegador. A aplicação estará funcionando com a nova arquitetura.