# Mensalize

[![CI](https://github.com/lucasschiavo95/mensalize/actions/workflows/ci.yml/badge.svg)](https://github.com/lucasschiavo95/mensalize/actions/workflows/ci.yml)

Cobrança automática de mensalidades para negócios com alunos.

Todo mês o sistema gera a cobrança de cada aluno, manda o link de pagamento por
Pix (WhatsApp ou e-mail) e dá baixa sozinho quando o Mercado Pago confirma.

![Painel com o resumo do mês, cobranças em atraso e próximos vencimentos](docs/img/painel.png)

![Lista de cobranças com filtros, WhatsApp, baixa manual e edição](docs/img/cobrancas.png)

<p align="center">
  <img src="docs/img/pix-celular.png" width="300" alt="Página de pagamento por Pix que o aluno abre no celular">
  &nbsp;&nbsp;
  <img src="docs/img/vencidas-celular.png" width="300" alt="Cobranças vencidas no celular">
</p>

<sub>Dados fictícios do comando `criar_demo`. O código Pix da imagem é de demonstração.</sub>

## O que faz

- Alunos, planos e matrículas (com desconto, pausa e encerramento)
- Importação de alunos colando a lista da planilha, com prévia antes de gravar e como desfazer
- Página de pagamento que confirma sozinha quando o Pix cai
- Cobranças geradas sozinhas todo mês, sem duplicar e sem pular meses
- Pix pelo Mercado Pago de cada negócio, com baixa automática pelo webhook
- Link de pagamento para mandar no WhatsApp; lembretes por e-mail antes e depois do vencimento
- Chave Pix do próprio negócio na cobrança, para quem não usa o Mercado Pago
- Baixa manual (dinheiro, transferência), com a data do pagamento, e que pode ser desfeita
- Correção de valor e vencimento de uma cobrança; a cancelada pode ser reaberta
- Cópia dos dados em planilhas, exclusão de aluno e encerramento da conta (LGPD)
- Backup diário do banco, criptografado, por e-mail
- Vários negócios no mesmo sistema, cada um vendo só os próprios dados

Feito com Django 6, HTMX e Tailwind. Roda com SQLite no seu computador e
PostgreSQL em produção, sem Redis nem fila: as tarefas do mês são um comando
agendado de hora em hora.

## Rodando no seu computador

Precisa de Python 3.13. No Windows, use o terminal Git Bash.

    python -m venv .venv
    source .venv/bin/activate        # Windows (Git Bash): source .venv/Scripts/activate
    pip install -r requirements-dev.txt
    cp .env.example .env             # troque o SECRET_KEY
    python manage.py migrate
    python manage.py criar_demo      # opcional: negócio de exemplo (e-mail demo@example.com, senha demo-mensalize)
    python manage.py runserver

Abra http://localhost:8000. Para criar uma conta do zero, use
http://localhost:8000/cadastro/.

As cobranças, o Pix e os lembretes saem quando a rotina roda. No computador,
rode à mão quando quiser:

    python manage.py rotina

Em desenvolvimento nenhum e-mail é enviado: eles aparecem no terminal do `runserver`.

## Testes

    python manage.py test
    ruff check . && ruff format --check .

O CI roda isso a cada push, com PostgreSQL, e confere também o CSS e a
configuração de produção.

## Documentação

- [Primeiro deploy](docs/deploy.md): passo a passo no Railway (ou no Render)
- [Produção](docs/producao.md): variáveis, agendamento da rotina, e-mail, backup e segurança
- [Mercado Pago](docs/mercadopago.md): configurar a aplicação, testar com usuários de teste
- [Desenvolvimento](docs/desenvolvimento.md): VS Code, CSS, Ruff, estrutura e decisões do projeto

## Próximos passos

- [ ] Testar o Mercado Pago com usuários de teste (precisa de túnel HTTPS)
- [ ] Primeiro deploy
- [ ] Pix Automático, quando o Mercado Pago liberar na API
