# Primeiro deploy (Railway)

Passo a passo para pôr o Mensalize no ar no [Railway](https://railway.com). Leva uns
30 minutos. No fim há o mesmo roteiro para o Render, e os detalhes de produção
(variáveis, backup, segurança) ficam em [producao.md](producao.md).

O Railway muda os nomes dos menus de vez em quando. Se algum não bater, procure
pelo que ele faz: o importante são os **comandos** e as **variáveis**, que são os
mesmos em qualquer hospedagem.

## O que você vai precisar

- Conta no Railway ligada ao GitHub. O teste grátis serve para começar; para
  ficar no ar, o plano Hobby (confira o preço em railway.com/pricing).
- Conta no [Brevo](https://www.brevo.com) (tem plano grátis), que manda a
  recuperação de senha, os lembretes e os avisos de erro:
  - em *SMTP & API* > *API Keys*, crie uma chave (não a de SMTP: o Railway
    bloqueia SMTP nos planos abaixo do Pro);
  - em *Senders*, cadastre e confirme o e-mail remetente;
  - em *Security* > *Authorized IPs*, deixe desligado o bloqueio de IPs
    desconhecidos: o endereço do servidor no Railway muda.
- O nome (ou razão social) e o documento de quem opera o sistema, e um e-mail
  de contato. Aparecem nos termos de uso e na privacidade (LGPD).

## 1. Criar o projeto

1. No Railway: **New Project** > **Deploy from GitHub repo** > `mensalize`.
   O primeiro deploy vai **falhar**: ainda faltam as variáveis. É normal.
2. No mesmo projeto: **Create** (ou **+ New**) > **Database** > **PostgreSQL**.
   Deixe o nome `Postgres`.
3. Abra o serviço `mensalize` > **Settings** > **Networking** > **Generate Domain**.
   Anote o endereço, algo como `mensalize-production.up.railway.app`.

## 2. Variáveis

No seu computador, na pasta do projeto (Git Bash):

    python scripts/preparar_deploy.py

Ele pergunta o endereço do passo 1.3, os e-mails de remetente e de contato, quem
é responsável pelo sistema e a chave de API do Brevo (`xkeysib-`); confere as
respostas, sorteia as chaves secretas, salva em `.env.producao` e copia tudo.

O `.env.producao` fica só no seu computador (está no `.gitignore`). Para mudar um
valor, edite o arquivo e rode de novo: ele só pergunta o que faltar. O Railway não
lê esse arquivo, porque monta o sistema a partir do GitHub: por isso é preciso colar.

1. No serviço `mensalize` > **Variables** > **Raw Editor**, apague o que houver,
   cole e salve. Não cole esse texto em nenhum outro lugar: ele tem as senhas.
2. Guarde num lugar seguro (gerenciador de senhas) a `CHAVE_CRIPTOGRAFIA`. Se
   ela se perder, cada negócio precisa conectar o Mercado Pago de novo.

Se preferir preencher à mão, `python scripts/variaveis_producao.py` mostra o bloco
com `TROQUE` no que falta: enquanto sobrar algum, o sistema não sobe e o log diz qual.

## 3. Comando de início

No serviço `mensalize` > **Settings** > **Deploy** > **Custom Start Command**:

    gunicorn

Só isso. Antes de atender, ele prepara os arquivos estáticos, confere a
configuração de produção e atualiza o banco (veja `gunicorn.conf.py`). Salve e
faça o deploy (**Deploy** ou **Redeploy**).

Nos logs do deploy, o certo é aparecer, nesta ordem:

    System check identified no issues
    Running migrations: ...      (ou "No migrations to apply")
    Booting worker with pid: ...

Abra o endereço: deve aparecer a página inicial do Mensalize. Crie sua conta em
**Começar** (`/cadastro/`).

## 4. Rotina de hora em hora

A rotina gera as cobranças e o Pix, manda os lembretes e renova os tokens do
Mercado Pago. Ela roda num segundo serviço, que liga, trabalha e desliga:

1. No projeto: **Create** > **GitHub Repo** > `mensalize` de novo. Renomeie o
   serviço para `rotina`.
2. **Variables** > **Raw Editor**: cole as **mesmas** variáveis do serviço
   `mensalize` (copie de lá pelo Raw Editor).
3. **Settings** > **Deploy**:
   - **Custom Start Command**: `python manage.py rotina`
   - **Cron Schedule**: `0 * * * *` (de hora em hora)
4. Não gere domínio para ele.

Na aba de deploys do `rotina` aparece cada execução; o log termina em
`Rotina concluída.`. Se alguma etapa falhar, chega um e-mail de aviso.

## 5. Conferir

Pelo terminal do serviço `mensalize` (Railway CLI: `railway ssh`, ou o botão de
terminal do serviço, se o seu plano tiver):

    python manage.py testar_aviso_erro     # chega um e-mail no CONTATO_EMAIL?
    python manage.py createsuperuser       # acesso ao admin, no endereço do ADMIN_URL

Se o e-mail não sair, o comando diz o motivo que o Brevo deu: chave errada,
remetente não confirmado ou IP não autorizado.

Depois, no celular: abra o endereço, entre, cadastre um aluno de teste e veja a
página de pagamento dele.

## Depois

- **Mercado Pago:** siga [mercadopago.md](mercadopago.md) com o endereço de
  produção e acrescente as `MERCADOPAGO_*` nos dois serviços.
- **Domínio próprio:** **Settings** > **Networking** > **Custom Domain**. Depois
  troque a `URL_PUBLICA` nos dois serviços (o domínio dela já é aceito, não
  precisa de `ALLOWED_HOSTS`) e as URLs cadastradas no Mercado Pago. Configure SPF
  e DKIM desse domínio no serviço de e-mail.
- **HSTS:** com tudo funcionando em HTTPS por alguns dias, suba `HSTS_SEGUNDOS`
  para `31536000`.
- **Backup:** no serviço da rotina, acrescente a variável `BACKUP_EMAIL` com o seu
  e-mail. Em até uma hora chega a primeira cópia do banco, criptografada, e depois
  uma por dia. Confira se ela abre (veja [producao.md](producao.md#backup)).

## No Render

O mesmo, com outros nomes:

| | Render |
|---|---|
| Banco | **New** > **Postgres**; use a *Internal Database URL* no `DATABASE_URL` |
| Serviço web | **New** > **Web Service** > repositório; Build: `pip install -r requirements.txt`; Start: `gunicorn` |
| Rotina | **New** > **Cron Job** > repositório; Schedule `0 * * * *`; Command: `python manage.py rotina` |
| Variáveis | as mesmas, em **Environment** de cada serviço |

No plano grátis do Render o serviço web dorme quando fica sem acesso e demora
para acordar, e o Cron Job é pago: para cobrar de verdade, use um plano pago.
