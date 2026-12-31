# Produção

O Mensalize precisa de três coisas numa hospedagem:

1. um **serviço web** Python (Gunicorn);
2. um **PostgreSQL**;
3. um **agendador** que rode `python manage.py rotina` de hora em hora.

Serve qualquer plataforma que tenha os três: Render, Railway, Fly.io, Heroku, ou
um servidor (VPS) com cron. Não precisa de Redis, fila nem Docker.

Passo a passo no Railway (e no Render): [deploy.md](deploy.md).

## Passos

**Build:** só instalar as dependências (a maioria das plataformas faz sozinha):

    pip install -r requirements.txt

**Início do serviço web:**

    gunicorn

O `gunicorn.conf.py` faz o resto antes de abrir as portas: `collectstatic`,
`check --deploy` e `migrate`. Se faltar algo na configuração (HTTPS, chave,
e-mail...), o sistema **não sobe** e o log diz o que corrigir; na maioria das
plataformas a versão anterior continua no ar. O CI sobe o sistema desse mesmo
jeito a cada push. Processos em paralelo: `WEB_CONCURRENCY` (padrão 2).

**Agendamento**, de hora em hora (Cron Job da plataforma, ou `crontab -e` num VPS):

    python manage.py rotina

A rotina gera as cobranças e o Pix, envia os lembretes, tenta de novo os avisos
do Mercado Pago que falharam e renova os tokens perto de vencer. Rodar duas vezes
não duplica nada, e se ela ficar parada, a próxima execução recupera o que
passou. Se alguma etapa falhar, as outras rodam e o comando termina com erro
(a plataforma costuma avisar por e-mail).

**Primeiro acesso:** abra `https://seu-dominio/cadastro/`. Para o admin, rode uma
vez `python manage.py createsuperuser` no terminal da plataforma.

## Variáveis de ambiente

`python scripts/variaveis_producao.py` gera todas, com as chaves já sorteadas;
depois é só trocar o que diz `TROQUE`. Ou rode `python scripts/preparar_deploy.py`,
que pergunta esses valores e copia tudo pronto.

| Variável | Valor |
|---|---|
| `SECRET_KEY` | longa e aleatória: `python -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `DATABASE_URL` | `postgres://USUARIO:SENHA@HOST:5432/BANCO` (a plataforma costuma preencher) |
| `URL_PUBLICA` | `https://` + seu domínio (vai nos links de pagamento). O domínio dela já é aceito: não precisa de `ALLOWED_HOSTS` |
| `HTTPS` | `True`: redireciona para HTTPS, cookies só em HTTPS e HSTS |
| `STATIC_COMPRIMIDO` | `True`: CSS com hash no nome e gzip, servidos pelo WhiteNoise |
| `CHAVE_CRIPTOGRAFIA` | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `BREVO_API_KEY` | chave da API do [Brevo](https://www.brevo.com). Envia por HTTPS |
| `EMAIL_URL` | no lugar da anterior, para usar SMTP: `smtp+tls://USUARIO:SENHA@smtp.exemplo.com:587` |
| `EMAIL_REMETENTE` | ex.: `Mensalize <nao-responda@seudominio.com.br>` |
| `CONTROLADOR` | quem opera o Mensalize, ex.: `Nome Sobrenome, CPF 000.000.000-00` ou razão social e CNPJ |
| `CONTATO_EMAIL` | e-mail para dúvidas e pedidos sobre dados (aparece nos termos e na privacidade) |
| `MERCADOPAGO_*` | veja [mercadopago.md](mercadopago.md) |

**Guarde a `CHAVE_CRIPTOGRAFIA`.** Os tokens do Mercado Pago ficam criptografados
com ela; se mudar, cada negócio precisa conectar o Mercado Pago de novo.

Opcionais:

- `ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS`: só para domínios além do da `URL_PUBLICA`
  (ex.: `www.` apontando para o mesmo sistema).

- `ADMIN_URL`: tira o admin de `/admin/` (ex.: `painel-x7k2/`).
- `HSTS_SEGUNDOS`: começa em 3600 (1 hora). Depois de confirmar que tudo abre em
  HTTPS, suba para `31536000` (1 ano). Diminuir depois não desfaz para quem já acessou.
- `PROXY_HTTPS=False`: só se o Gunicorn receber o HTTPS direto, sem proxy na
  frente (Render, Railway, Fly, Heroku e Nginx usam proxy).
- `AVISO_ERROS_EMAIL`: quem recebe os avisos de erro (padrão: `CONTATO_EMAIL`).
- `LOG_LEVEL`: `INFO` por padrão. Os logs vão para a saída padrão (a aba de logs da plataforma).
- `DIAS_ANTECEDENCIA_COBRANCA` (7), `ITENS_POR_PAGINA` (30),
  `LEMBRETES_HORA_INICIO` e `LEMBRETES_HORA_FIM` (8 e 20),
  `LOGIN_MAX_TENTATIVAS` e `LOGIN_BLOQUEIO_MINUTOS` (5 e 15).

## Avisos de erro

Em produção, cada erro manda um e-mail com o que deu errado: página com erro 500,
etapa da rotina que falhou, token do Mercado Pago que não renovou. Vai para o
`CONTATO_EMAIL`, ou para outros endereços em `AVISO_ERROS_EMAIL` (separados por
vírgula). O mesmo erro avisa no máximo uma vez a cada 10 minutos, e as
configurações secretas aparecem mascaradas.

Depois de configurar o e-mail, confira:

    python manage.py testar_aviso_erro

## E-mail

Usado na recuperação de senha, nos lembretes e nos avisos de erro. Há dois jeitos:

- **Brevo pela API** (`BREVO_API_KEY`): sai por HTTPS e funciona em qualquer hospedagem.
- **SMTP** (`EMAIL_URL`): qualquer serviço (Resend, Amazon SES, Mailgun...). Confira
  antes se a hospedagem deixa: o Railway bloqueia SMTP nos planos abaixo do Pro.

Configure SPF e DKIM do seu domínio no serviço, senão os e-mails tendem a cair no spam.

## Backup

Com `BACKUP_EMAIL` definido no serviço da rotina, ela manda para esse endereço
uma cópia do banco por dia, criptografada com a `CHAVE_CRIPTOGRAFIA`. Apague as
que tiverem mais de 30 dias (a política de privacidade promete isso) e guarde a
chave num segundo lugar seguro: sem ela, nenhuma cópia abre.

**Conferir se abre** (faça de vez em quando). Salve o anexo na pasta do projeto,
no computador que tem o `.env.producao`:

    python manage.py restaurar_backup mensalize-backup-AAAA-MM-DD.txt --conferir

**Restaurar.** Só funciona num banco vazio, para nunca misturar nem apagar dados:

1. Crie um PostgreSQL novo e ponha o endereço dele no `DATABASE_URL`. Use a
   mesma `CHAVE_CRIPTOGRAFIA` de antes.
2. `python manage.py migrate`
3. `python manage.py restaurar_backup mensalize-backup-AAAA-MM-DD.txt`

Volta tudo daquele dia: contas (com a mesma senha), alunos, cobranças e conexões
com o Mercado Pago. O que foi feito depois da cópia se perde, e um aluno excluído
depois dela reaparece: exclua de novo.

O anexo vai até 4 MB, o que dá para milhares de cobranças. Se passar disso, a
rotina avisa por e-mail: aí use o backup da hospedagem (no Railway, plano Pro) ou:

    pg_dump "$DATABASE_URL" | gzip > mensalize-$(date +%F).sql.gz
    # restaurar: gunzip -c ARQUIVO.sql.gz | psql "$DATABASE_URL"

## O que já vem protegido

- **Limite de login:** 5 senhas erradas para a mesma conta bloqueiam por 15 minutos,
  também no admin. A contagem fica numa tabela do banco (criada pelo `migrate`), então
  vale para todos os processos do Gunicorn.
- **Recuperar senha:** a tela responde igual exista ou não a conta; no máximo 3 pedidos
  por e-mail por hora; o link vale 1 hora e uma vez só.
- **Nenhum script de terceiros:** CSS e htmx são servidos pelo próprio sistema.
- **Cabeçalhos:** `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`
  (o link de pagamento não vaza para outros sites).
- **Webhook do Mercado Pago com assinatura conferida**, e o pagamento sempre consultado
  na API antes da baixa.
