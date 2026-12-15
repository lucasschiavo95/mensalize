# Mensalize

Cobrança recorrente para escolinhas, professores e personal trainers.
Django 5 + HTMX + Tailwind, PostgreSQL e Celery/Redis.

## Rodando com Docker

    cp .env.example .env
    docker compose up --build
    docker compose exec web python manage.py migrate
    docker compose exec web python manage.py createsuperuser

Acesse http://localhost:8000 (app) e http://localhost:8000/admin (painel interno).

## Rodando sem Docker (SQLite)

    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    echo -e "SECRET_KEY=dev\nDEBUG=True" > .env
    python manage.py migrate
    python manage.py runserver

## Windows

O Django lê o `.env` sozinho ao iniciar; o que você ativa é o ambiente virtual.
Os comandos abaixo são do PowerShell, dentro da pasta do projeto.

### Opção 1 – só Python (SQLite, sem Redis/Celery)

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    copy .env.example .env
    # edite o .env: apague a linha DATABASE_URL e troque o SECRET_KEY
    python manage.py migrate
    python manage.py createsuperuser
    python manage.py runserver

Se o PowerShell bloquear o `Activate.ps1`, rode uma vez:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Sem Celery, gere as cobranças manualmente:

    python manage.py gerar_cobrancas

### Opção 2 – tudo no Docker Desktop

    copy .env.example .env
    docker compose up --build
    docker compose exec web python manage.py migrate
    docker compose exec web python manage.py createsuperuser

### Opção 3 – Django no Windows, Celery/Postgres/Redis no Docker

Bom para desenvolver: você roda e depura o Django direto no Windows, e o
Celery (que não tem suporte oficial no Windows) roda no Docker.
Os dois precisam usar o **mesmo Postgres**, então não use SQLite aqui.

    copy .env.example .env      # mantenha DATABASE_URL e REDIS_URL apontando para localhost
    docker compose up -d db redis worker beat
    .venv\Scripts\Activate.ps1
    python manage.py migrate
    python manage.py runserver

Dentro dos containers, o `docker-compose.yml` sobrescreve `DATABASE_URL` e
`REDIS_URL` para os hosts internos (`db` e `redis`), então o mesmo `.env`
serve para os dois lados.

Ver os logs do Celery:

    docker compose logs -f worker beat

## VS Code

A pasta `.vscode` já vem configurada:

- ao abrir o projeto, o VS Code sugere instalar as extensões recomendadas (Python, Django, Docker, Tailwind)
- usa a `.venv` como interpretador e o Git Bash como terminal padrão no Windows
- trata os `.html` da pasta `templates` como templates Django
- **F5** roda o servidor com o debugger; também há as opções "Testes" e "Gerar cobranças"

Crie a `.venv` antes de abrir o projeto (ou rode **Python: Select Interpreter** depois).

## Testes

    python manage.py test

## Comandos úteis

    python manage.py gerar_cobrancas   # gera cobranças sem depender do Celery

## Estrutura

- `apps/organizacoes` – tenant (Organizacao, Membro), middleware que define `request.organizacao`, cadastro, onboarding e dashboard
- `apps/alunos` – Aluno, Plano, Matricula
- `apps/financeiro` – Cobranca, EventoWebhook, Notificacao, geração de cobranças (`services.py`) e tasks do Celery

## Decisões

- **Multi-tenant:** todo model de negócio herda de `DaOrganizacao`; as views sempre filtram com `.da(request.organizacao)`. Há testes de isolamento.
- **Dinheiro em centavos** (inteiro).
- **Vencimento entre os dias 1 e 28**, garantido por constraint no banco.
- **Geração idempotente:** `UNIQUE(matricula, competencia)` impede cobrança duplicada.
- **Webhooks idempotentes:** `EventoWebhook.gateway_event_id` é único.

## Próximos passos

- [ ] Integração com o gateway (Asaas) em sandbox: criar cobrança Pix e receber webhook
- [ ] Lembretes por e-mail (D-3, D0, D+3) com Celery
- [ ] Tailwind compilado (em vez do CDN) para produção
- [ ] Editar e encerrar matrícula
