# Desenvolvimento

## VS Code

A pasta `.vscode` já vem configurada:

- ao abrir o projeto, o VS Code sugere as extensões recomendadas (Python, Ruff, Django, Tailwind);
- usa a `.venv` como interpretador e o Git Bash como terminal padrão no Windows;
- **F5** roda o servidor com o debugger; também há "Testes" e "Rotina";
- **Terminal > Run Task > Tailwind: watch** recompila o CSS enquanto você edita os templates;
- ao salvar um `.py`, o Ruff formata o arquivo e organiza os imports.

Crie a `.venv` antes de abrir o projeto (ou rode **Python: Select Interpreter** depois).

## Comandos

    python manage.py rotina               # cobranças, Pix, lembretes, webhooks pendentes e tokens
    python manage.py criar_demo           # dados de demonstração (só com DEBUG=True)
    python manage.py testar_mercadopago   # testa a integração contra a API real (docs/mercadopago.md)
    python manage.py testar_aviso_erro    # manda um e-mail de teste para quem recebe os avisos de erro

Para testar no PostgreSQL em vez do SQLite, defina `DATABASE_URL` no `.env`.

## CSS (Tailwind)

O CSS é compilado com o Tailwind 4 (sem Node) e o resultado, `static/css/app.css`,
fica no repositório: quem só roda o projeto não compila nada. Ao mudar classes
nos templates:

    python scripts/tailwind.py watch   # recompila a cada mudança (deixe aberto)
    python scripts/tailwind.py build   # compila uma vez
    python scripts/tailwind.py check   # avisa se o app.css ficou desatualizado (o CI roda)

Na primeira vez, o script baixa o executável oficial do Tailwind para `.tailwind/`
(fora do Git) e confere o SHA-256. Estilos próprios ficam em `assets/tailwind.css`;
não edite o `app.css` à mão.

## Qualidade do código

O [Ruff](https://docs.astral.sh/ruff/) faz o lint e a formatação (configuração no
`pyproject.toml`, versão fixada no `requirements-dev.txt`):

    ruff check --fix .
    ruff format .

O CI (`.github/workflows/ci.yml`) roda a cada push e pull request: Ruff, CSS em
dia, `check`, migrações esquecidas, testes no PostgreSQL 17 e a configuração de
produção (`check --deploy` e a rotina). O Dependabot abre pull requests mensais
com versões novas das dependências.

## Estrutura

- `apps/organizacoes`: negócio (Organizacao, Membro), middleware que define `request.organizacao`,
  cadastro, onboarding, painel e segurança do login
- `apps/alunos`: Aluno, Plano, Matricula
- `apps/financeiro`: Cobranca, EventoWebhook, Notificacao, ContaMercadoPago; geração de
  cobranças e Pix (`services.py`), lembretes (`lembretes.py`) e o comando `rotina`
- `apps/financeiro/gateways`: interface comum (`base.py`) e Mercado Pago (`mercadopago.py`)
- `templates/legal/`: termos de uso e política de privacidade; `templates/organizacoes/inicio.html`:
  página inicial pública
- `config/checks.py`: verificações de produção (`check --deploy`); `config/avisos.py`: aviso de erro por e-mail

## Decisões

- **Multi-tenant:** todo model de negócio herda de `DaOrganizacao`; as views sempre
  filtram com `.da(request.organizacao)`. Há testes de isolamento.
- **Dinheiro em centavos** (inteiro). **Vencimento entre os dias 1 e 28**, garantido no banco.
- **Geração idempotente:** `UNIQUE(matricula, competencia)` impede cobrança duplicada.
  Se a rotina ficar parada, a próxima execução gera os meses que passaram (até 12),
  nunca antes de `cobrar_a_partir_de` (cadastro ou reativação da matrícula).
- **Sem fila:** tudo o que é periódico está no comando `rotina`, agendado de hora em
  hora; o webhook é processado na hora e, se falhar, a rotina tenta de novo. Redis e
  Celery só valem a pena quando o volume pedir.
- **Erros avisados por e-mail, sem serviço externo:** o `AdminEmailHandler` do Django, com
  limite de 1 e-mail a cada 10 minutos por erro. Um Sentry só compensa com mais clientes.
- **Baixa manual pode ser desfeita; pagamento do gateway, não** (`baixa_manual`).
  Estorno no Mercado Pago só reabre cobrança paga por Pix.
- **Cancelar cobrança cancela o Pix antes.** Se já foi pago, recusa; se o pagamento
  chegar depois, a cobrança vira paga (o dinheiro entrou).
- **Editar matrícula ou plano só muda as próximas cobranças.** Pausar ou encerrar não
  cancela as pendentes sozinho: o sistema avisa quantas ficaram.
- **Webhook não é fonte de verdade:** o pagamento é consultado na API, com referência
  e valor conferidos. `EventoWebhook.gateway_event_id` único torna o processamento idempotente.
- **Tokens dos clientes criptografados** (Fernet).
- **Lembretes com janela, não dia exato:** a tabela `Notificacao` (única por cobrança
  e tipo) garante que nenhum sai duas vezes.
- **Limite de login por conta, não por IP:** (e-mail e nome de usuário contam juntos) atrás de um proxy todos chegam com o
  mesmo IP. A contagem fica no cache, numa tabela do banco.
- **Listas paginadas com ordem total:** o desempate pela chave impede item repetido ou
  sumido entre páginas.
- **Gateway atrás de uma interface:** adicionar outro não muda o resto do sistema.
- **Aceite dos termos com versão:** o cadastro grava `AceiteTermos` com a versão vigente
  (`TERMOS_VERSAO`, em `apps/organizacoes/models.py`). Ao mudar o texto de `templates/legal/`,
  atualize essa data. Os textos são um modelo: revise com um advogado antes de ter clientes.
