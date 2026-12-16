# Mensalize

[![CI](https://github.com/lucasschiavo95/mensalize/actions/workflows/ci.yml/badge.svg)](https://github.com/lucasschiavo95/mensalize/actions/workflows/ci.yml)

Cobrança recorrente para escolinhas, professores e personal trainers.
Django 6 + HTMX + Tailwind, PostgreSQL e Celery/Redis.

Todo mês o sistema gera as cobranças de cada aluno, manda o link de pagamento por
Pix (WhatsApp ou e-mail) e dá baixa sozinho quando o Mercado Pago confirma.

![Painel com o resumo do mês, cobranças em atraso e próximos vencimentos](docs/img/painel.png)

![Lista de cobranças com filtros, WhatsApp, baixa manual e cancelamento](docs/img/cobrancas.png)

<p align="center">
  <img src="docs/img/pix-celular.png" width="300" alt="Página de pagamento por Pix que o aluno abre no celular">
  &nbsp;&nbsp;
  <img src="docs/img/vencidas-celular.png" width="300" alt="Cobranças vencidas no celular">
</p>

<sub>Dados fictícios do comando `criar_demo`. O código Pix da imagem é de demonstração.</sub>

## Rodando com Docker

    cp .env.example .env
    docker compose up --build
    docker compose exec web python manage.py migrate
    docker compose exec web python manage.py createsuperuser

Acesse http://localhost:8000 (app) e http://localhost:8000/admin (painel interno;
o endereço muda com `ADMIN_URL`).

## Rodando sem Docker (SQLite)

    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements-dev.txt
    echo -e "SECRET_KEY=dev\nDEBUG=True" > .env
    python manage.py migrate
    python manage.py criar_demo    # opcional: escolinha de exemplo (usuário demo, senha demo-mensalize)
    python manage.py runserver

## Windows

O Django lê o `.env` sozinho ao iniciar; o que você ativa é o ambiente virtual.
Os comandos abaixo são do PowerShell, dentro da pasta do projeto.

### Opção 1 – só Python (SQLite, sem Redis/Celery)

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements-dev.txt
    copy .env.example .env
    # edite o .env: apague a linha DATABASE_URL e troque o SECRET_KEY
    python manage.py migrate
    python manage.py createsuperuser
    python manage.py runserver

Se o PowerShell bloquear o `Activate.ps1`, rode uma vez:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Sem Celery, gere as cobranças e envie os lembretes manualmente:

    python manage.py gerar_cobrancas
    python manage.py enviar_lembretes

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

## Mercado Pago (Pix)

Cada negócio conecta a **própria** conta do Mercado Pago em *Configurações*
(botão "Conectar com Mercado Pago", via OAuth). O dinheiro cai direto na conta
dele; o Mensalize só guarda o token, criptografado, para gerar o Pix e
consultar os pagamentos.

Como funciona:

- a tarefa diária gera as cobranças e o Pix de cada uma (`gerar_cobrancas` faz o mesmo à mão);
- se o Pix não existir ou tiver expirado, a página de pagamento gera um na hora;
- o Mercado Pago avisa o pagamento pelo webhook; o sistema **consulta o pagamento na API**
  (não confia no aviso), confere referência e valor, e dá baixa;
- estorno volta a cobrança para pendente; Pix cancelado ou expirado libera um novo;
- o token do cliente vale 180 dias e é renovado automaticamente.

### Configurar (uma vez, como dono do Mensalize)

1. Crie uma aplicação em https://www.mercadopago.com.br/developers/panel/app
   (produto: pagamentos online / Checkout API).
2. Em **URLs de redirecionamento**, cadastre
   `https://SEU-DOMINIO/integracoes/mercadopago/retorno/`.
3. Em **Webhooks**, cadastre `https://SEU-DOMINIO/webhooks/mercadopago/`,
   marque o evento **Pagamentos** e copie a **assinatura secreta**.
4. Preencha no `.env`: `MERCADOPAGO_CLIENT_ID`, `MERCADOPAGO_CLIENT_SECRET`,
   `MERCADOPAGO_WEBHOOK_SECRET`, `URL_PUBLICA` e `CHAVE_CRIPTOGRAFIA`.

O Mercado Pago só aceita endereços **HTTPS públicos**. Para testar no seu
computador, use um túnel e coloque a URL dele em `URL_PUBLICA`:

    ngrok http 8000          # ou: cloudflared tunnel --url http://localhost:8000

Para testes sem dinheiro de verdade, crie **usuários de teste** no painel
(um vendedor e um comprador): conecte o vendedor no Mensalize e pague o Pix
com o comprador.

Para conferir a integração contra a API de verdade (gera um Pix, consulta o
pagamento e processa um webhook dele, desfazendo tudo no banco no final):

    python manage.py testar_mercadopago --organizacao SLUG-DO-NEGOCIO
    # ou, sem passar pelo botão de conexão, com o token do vendedor de teste:
    MERCADOPAGO_TOKEN_TESTE=APP_USR-... python manage.py testar_mercadopago

No ambiente de testes do Mercado Pago o Pix fica **pendente** (não dá para
pagar um Pix de teste); a baixa automática só acontece com pagamento aprovado.

O aluno (ou o responsável) precisa ter **e-mail** cadastrado: o Mercado Pago
exige o e-mail do pagador para gerar o Pix.

**Importante:** guarde a `CHAVE_CRIPTOGRAFIA`. Se ela mudar, os tokens salvos
deixam de abrir e cada negócio precisa conectar o Mercado Pago de novo.

## Produção (segurança)

A imagem do `Dockerfile` roda `manage.py check --deploy --fail-level WARNING`
antes de subir o Gunicorn: **com configuração insegura, o container não sobe** e
mostra o que falta. Para conferir antes, rode o mesmo comando com as variáveis de
produção.

Variáveis obrigatórias:

| Variável | Valor |
|---|---|
| `DEBUG` | `False` (o padrão) |
| `SECRET_KEY` | longa e aleatória: `python -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `CHAVE_CRIPTOGRAFIA` | chave Fernet (comando na seção do Mercado Pago). Guarde: sem ela os tokens não abrem |
| `HTTPS` | `True`: redireciona para HTTPS, cookies só em HTTPS e HSTS |
| `ALLOWED_HOSTS` | seu domínio, ex.: `mensalize.com.br` |
| `CSRF_TRUSTED_ORIGINS` | `https://` + seu domínio |
| `URL_PUBLICA` | `https://` + seu domínio |
| `MERCADOPAGO_WEBHOOK_SECRET` | obrigatório se `MERCADOPAGO_CLIENT_ID` estiver definido |
| `EMAIL_URL` | servidor SMTP, ex.: `smtp+tls://USUARIO:SENHA@smtp-relay.brevo.com:587` |
| `EMAIL_REMETENTE` | ex.: `Mensalize <nao-responda@seudominio.com.br>` |

Recomendadas:

- `ADMIN_URL`: tira o admin de `/admin/` (ex.: `painel-x7k2/`).
- `CACHE_URL=rediscache://SEU-REDIS:6379/1`: o limite de login vale entre todos
  os processos do Gunicorn. Sem isso, cada processo conta à parte.
- `HSTS_SEGUNDOS`: começa em 3600 (1 hora). Depois de confirmar que tudo abre em
  HTTPS, suba para `31536000` (1 ano). O navegador guarda esse prazo: diminuir
  depois não desfaz para quem já acessou.
- `PROXY_HTTPS=False` só se o Gunicorn receber o HTTPS direto, sem proxy na
  frente (Caddy, Render, Railway, Fly e Nginx usam proxy, então deixe como está).

O que já vem ligado:

- **Limite de login:** 5 senhas erradas para o mesmo usuário bloqueiam novas
  tentativas por 15 minutos (`LOGIN_MAX_TENTATIVAS`, `LOGIN_BLOQUEIO_MINUTOS`).
  Vale também para o login do admin.
- **Nenhum script de terceiros:** o CSS compilado e o htmx são servidos pelo próprio
  sistema (WhiteNoise), então nenhum CDN pode trocar o código das páginas.
- **Container sem root**, e `.env` fora da imagem (`.dockerignore`).
- Cabeçalhos do Django: `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`
  (o link de pagamento não vaza para outros sites).

## Deploy (servidor com Docker)

O `docker-compose.prod.yml` sobe tudo num servidor (VPS) com Docker: Caddy (HTTPS
automático com Let's Encrypt), Gunicorn, Celery (worker e beat), PostgreSQL e Redis.
Só o Caddy abre portas (80 e 443); banco e Redis ficam fora da internet.

Serve qualquer VPS Linux com 1–2 GB de RAM (Hetzner, DigitalOcean, Contabo, Oracle
Cloud, Magalu Cloud...).

1. **DNS:** crie um registro `A` do seu domínio apontando para o IP do servidor.
2. **Servidor:** instale o Docker ([docs.docker.com/engine/install](https://docs.docker.com/engine/install/))
   e libere as portas 80 e 443 no firewall.
3. **Código e configuração:**

        git clone https://github.com/lucasschiavo95/mensalize.git
        cd mensalize
        cp deploy/producao.env.example .env
        nano .env    # domínio, chaves, e-mail; os comandos para gerar as chaves estão no arquivo

4. **Subir:**

        docker compose -f docker-compose.prod.yml up -d --build

   O serviço `migrar` roda as migrações e termina; o site sobe depois dele. Se
   alguma configuração estiver insegura, o `web` não sobe e o log diz o que falta:
   `docker compose -f docker-compose.prod.yml logs web`.
5. **Primeiro acesso:** abra `https://seu-dominio/cadastro/`. Para o admin:

        docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser

6. **Mercado Pago** (se usar): no painel, cadastre o webhook
   `https://seu-dominio/webhooks/mercadopago/` e o retorno do OAuth
   `https://seu-dominio/integracoes/mercadopago/retorno/`.

**Atualizar** para a versão mais nova do código:

    git pull
    VERSAO=$(git rev-parse --short HEAD) docker compose -f docker-compose.prod.yml up -d --build

(`VERSAO` aparece no Sentry: dá para saber qual deploy causou um erro.)

**Backup** do banco: `sh deploy/backup.sh` gera `backups/mensalize-DATA.sql.gz` e
apaga os com mais de 14 dias. Agende todo dia (`crontab -e`) e copie a pasta
`backups/` para fora do servidor de vez em quando; o comando para restaurar está
no próprio script.

**Logs:** `docker compose -f docker-compose.prod.yml logs -f web worker`. O
`LOG_LEVEL` (padrão `INFO`) controla o detalhe. Os logs giram sozinhos (até 50 MB
por serviço).

**Saúde:** o Docker chama `/saude/` (banco e Redis respondendo) a cada 30 s e
mostra o `web` como `unhealthy` se falhar. O Caddy não expõe esse endereço.

O CI sobe esse mesmo compose a cada push (job **Deploy**) e testa HTTPS, CSS,
worker e backup.

## Sentry (avisos de erro)

Com `SENTRY_DSN` definido, todo erro em produção (no site e nas tarefas do
Celery) vai para o [Sentry](https://sentry.io), que avisa por e-mail. O plano
grátis basta.

1. Crie uma conta e um projeto **Django** no Sentry.
2. Copie o DSN (Settings > Projects > Client Keys) para `SENTRY_DSN` no `.env`.
3. Suba de novo e confira: `docker compose -f docker-compose.prod.yml exec web python manage.py testar_sentry`.

O que é enviado: o erro, as linhas de código, a URL (sem o token dos links de
pagamento) e os ids do usuário e da organização. **Não** vão nomes, e-mails,
telefones, corpo de formulários e webhooks, cookies, variáveis locais nem
parâmetros das consultas SQL (`config/sentry.py`).

Também vem ligado:

- **Desempenho:** 10% das requisições são medidas (`SENTRY_AMOSTRA_TRACES`, de 0 a 1).
- **Crons:** cada tarefa agendada do Celery vira um monitor; o Sentry avisa se a
  geração de cobranças ou o envio de lembretes falhar **ou não rodar**.

## VS Code

A pasta `.vscode` já vem configurada:

- ao abrir o projeto, o VS Code sugere instalar as extensões recomendadas (Python, Django, Docker, Tailwind)
- usa a `.venv` como interpretador e o Git Bash como terminal padrão no Windows
- trata os `.html` da pasta `templates` como templates Django
- **F5** roda o servidor com o debugger; também há as opções "Testes" e "Gerar cobranças"
- **Terminal > Run Task > Tailwind: watch** recompila o CSS enquanto você edita os templates
- ao salvar um `.py`, o Ruff formata o arquivo; com Ctrl+S explícito também organiza os imports e corrige o que dá

Crie a `.venv` antes de abrir o projeto (ou rode **Python: Select Interpreter** depois).

## E-mail e recuperação de senha

Em "Entrar" há o link **Esqueci minha senha**: a pessoa digita o e-mail do
cadastro e recebe um link que vale por 1 hora e só pode ser usado uma vez. Logado,
dá para trocar a senha em **Configurações > Alterar senha**.

Em desenvolvimento nada é enviado: o e-mail aparece no terminal onde o
`runserver` está rodando, com o link para copiar.

Em produção, defina `EMAIL_URL` com um serviço de SMTP (Brevo, Resend, Amazon
SES, Mailgun...) e `EMAIL_REMETENTE` com um endereço do seu domínio. Configure
SPF e DKIM do domínio no serviço escolhido, senão os e-mails tendem a cair no spam.
Sem `EMAIL_URL`, o container de produção não sobe (veja "Produção").

Proteções: a tela responde igual exista ou não a conta (não serve para descobrir
quem é cliente), no máximo 3 pedidos por e-mail por hora, e trocar a senha
desconecta as outras sessões e libera o bloqueio de login.

## Lembretes por e-mail

Cada negócio liga em **Configurações > Lembretes por e-mail** (vem desligado).
Quem paga (o e-mail do responsável ou, sem ele, o do aluno) recebe:

- 3 dias antes do vencimento (ou na véspera, se a cobrança foi criada depois);
- no dia do vencimento;
- 3 dias depois, se ainda estiver em aberto (até 10 dias de atraso: ligar o
  recurso não manda e-mail de cobranças antigas).

Só para cobranças pendentes, entre 8h e 20h (`LEMBRETES_HORA_INICIO` e
`LEMBRETES_HORA_FIM`). O e-mail sai como "Nome do negócio via Mensalize", com o
link do Pix se o Mercado Pago estiver conectado, e as respostas vão para o e-mail
do dono. Cada lembrete sai uma vez só; se o servidor de e-mail falhar, tenta de
novo na hora seguinte, até 3 vezes. O histórico fica no admin (Notificações) e a
linha da cobrança mostra quando saiu o último.

O Celery roda o envio de hora em hora. Sem Celery (Windows, opção 1), rode
`python manage.py enviar_lembretes`. Em desenvolvimento, os e-mails aparecem no
terminal.

## CSS (Tailwind)

O CSS é compilado com o Tailwind 4 (sem Node) e o resultado, `static/css/app.css`,
fica no repositório: quem só roda o projeto não precisa compilar nada.

Ao mudar classes nos templates, recompile:

    python scripts/tailwind.py watch   # recompila a cada mudança (deixe aberto)
    python scripts/tailwind.py build   # compila uma vez
    python scripts/tailwind.py check   # avisa se o app.css ficou desatualizado

Na primeira vez, o script baixa o executável oficial do Tailwind para a pasta
`.tailwind/` (fora do Git) e confere o SHA-256 antes de usar. Classes e estilos
próprios ficam em `assets/tailwind.css`; não edite o `app.css` à mão.

Em produção, a imagem Docker roda o `collectstatic`: os arquivos ganham um hash
no nome (cache longo no navegador) e versão `.gz`, servidos pelo WhiteNoise.

## Testes

    python manage.py test

Localmente os testes usam SQLite. No GitHub, o CI (`.github/workflows/ci.yml`) roda
a cada push no `main` e em cada pull request:

- **Testes (PostgreSQL):** `check`, migrações esquecidas e os testes no PostgreSQL 17,
  o mesmo banco de produção;
- **Ruff:** lint e formatação (veja "Qualidade do código");
- **CSS em dia:** `scripts/tailwind.py check`;
- **Imagem de produção:** build do `Dockerfile`, que a imagem recusa configuração
  insegura e que sobe servindo o CSS;
- **Deploy:** sobe o `docker-compose.prod.yml` inteiro e testa HTTPS, worker e backup.

O Dependabot abre pull requests uma vez por mês com versões novas das actions e das
dependências Python; o CI de cada um mostra se a atualização quebra algo.

## Qualidade do código

O [Ruff](https://docs.astral.sh/ruff/) faz o lint e a formatação. A configuração fica
no `pyproject.toml` (linhas de até 120 caracteres; regras do pyflakes, bugbear, Django,
imports ordenados, datetime sem fuso, entre outras) e a versão é fixada no
`requirements-dev.txt`, para o seu computador e o CI formatarem igual.

    ruff check .          # aponta problemas
    ruff check --fix .    # corrige o que dá para corrigir sozinho
    ruff format .         # formata o código

O CI falha se algum arquivo não estiver formatado ou tiver problema apontado pelo
`ruff check`. As migrações (geradas pelo Django) ficam de fora.

## Comandos úteis

    python manage.py criar_demo           # dados de demonstração (só com DEBUG=True)
    python manage.py gerar_cobrancas      # gera cobranças e Pix sem depender do Celery
    python manage.py enviar_lembretes     # envia os lembretes por e-mail devidos agora
    python manage.py testar_mercadopago   # testa a integração contra a API real (veja "Mercado Pago")

## Estrutura

- `apps/organizacoes` – tenant (Organizacao, Membro), middleware que define `request.organizacao`, cadastro, onboarding e dashboard
- `apps/alunos` – Aluno, Plano, Matricula
- `apps/financeiro` – Cobranca, ContaMercadoPago, EventoWebhook, Notificacao, geração de cobranças e de Pix (`services.py`), lembretes por e-mail (`lembretes.py`) e tasks do Celery
- `apps/financeiro/gateways` – interface comum (`base.py`) e integração com o Mercado Pago (`mercadopago.py`)
- `assets/tailwind.css` – fonte do CSS; `static/css/app.css` é gerado a partir dela por `scripts/tailwind.py`
- `config/checks.py` – verificações de produção (`manage.py check --deploy`)
- `config/sentry.py` – Sentry (o que é e o que não é enviado); `config/saude.py` – `/saude/`
- `docker-compose.prod.yml` e `deploy/` – produção (Caddy, modelo do `.env`, backup)

## Decisões

- **Multi-tenant:** todo model de negócio herda de `DaOrganizacao`; as views sempre filtram com `.da(request.organizacao)`. Há testes de isolamento.
- **Dinheiro em centavos** (inteiro).
- **Vencimento entre os dias 1 e 28**, garantido por constraint no banco.
- **Geração idempotente:** `UNIQUE(matricula, competencia)` impede cobrança duplicada.
- **Meses perdidos são recuperados:** se a tarefa ficar parada, a próxima execução gera os meses que passaram, a partir da última cobrança. Nunca cobra antes de `cobrar_a_partir_de` (data do cadastro ou da reativação da matrícula), então não cobra meses anteriores ao cadastro nem meses em pausa. Teto de 12 meses por execução.
- **Aluno inativo não é cobrado**, e a baixa manual só vale para cobrança pendente.
- **Baixa manual pode ser desfeita; pagamento do gateway, não.** O campo `baixa_manual` separa os dois. Estorno no Mercado Pago só reabre cobrança paga por Pix.
- **Cancelar cobrança cancela o Pix no Mercado Pago antes.** Se o Pix já foi pago, o cancelamento é recusado; se o pagamento chegar depois do cancelamento, a cobrança vira paga (o dinheiro entrou).
- **Editar matrícula ou plano só muda as próximas cobranças**; as já geradas guardam valor e vencimento. Pausar ou encerrar não cancela cobranças pendentes sozinho: o sistema avisa quantas ficaram para você decidir.
- **Webhooks idempotentes:** `EventoWebhook.gateway_event_id` é único.
- **Webhook não é fonte de verdade:** o pagamento é sempre consultado na API do gateway, com referência e valor conferidos.
- **Tokens de clientes criptografados** no banco (Fernet).
- **Lembretes com janela, não dia exato:** se a tarefa ficar parada, o lembrete ainda sai depois; a tabela `Notificacao` (única por cobrança e tipo) garante que nunca sai duas vezes.
- **CSS compilado no repositório:** quem clona não precisa de Node nem de compilar; o `scripts/tailwind.py check` (bom para o CI) pega o CSS esquecido sem recompilar.
- **Produção recusa configuração insegura:** verificações próprias em `config/checks.py` somadas às do Django, rodadas antes de subir o container.
- **Limite de login no backend de autenticação** (`apps/organizacoes/seguranca.py`), por usuário, não por IP: atrás de um proxy todo mundo chega com o mesmo IP, e bloquear por IP derrubaria o login de todos.
- **Listas paginadas** (alunos, cobranças e histórico do aluno; `ITENS_POR_PAGINA`, padrão 30) com ordem total: o desempate pela chave garante que nenhum item aparece em duas páginas nem some entre elas. Os links da paginação mantêm a busca e o filtro de status.
- **Gateway atrás de uma interface:** adicionar outro (ex.: Asaas) não muda o resto do sistema.

## Próximos passos

- [x] Integração com o Mercado Pago: Pix por cobrança, baixa automática via webhook
- [ ] Testar a integração com usuários de teste do Mercado Pago (exige túnel HTTPS)
- [ ] Pix Automático (quando o Mercado Pago liberar na API)
- [x] Lembretes por e-mail (D-3, D0, D+3) com Celery
- [x] CI no GitHub Actions
- [x] Configurações de segurança para produção
- [x] Lint e formatação com Ruff
- [x] Paginação das listas
- [x] Deploy com Docker Compose (Caddy + HTTPS), backup e Sentry
- [x] Prints no README e dados de demonstração (`criar_demo`)
- [x] Tailwind compilado (em vez do CDN) para produção
- [x] Recuperar e alterar senha
- [x] Histórico de cobranças na página do aluno
- [x] Editar, pausar, reativar e encerrar matrícula; editar e desativar plano
- [x] Desfazer baixa manual e cancelar cobrança
