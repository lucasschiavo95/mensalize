# Mercado Pago (Pix)

Cada negócio conecta a **própria** conta do Mercado Pago em *Configurações*
(botão "Conectar com Mercado Pago", via OAuth). O dinheiro cai direto na conta
dele; o Mensalize só guarda o token, criptografado, para gerar o Pix e consultar
os pagamentos.

## Como funciona

- A rotina gera as cobranças e o Pix de cada uma; se o Pix não existir ou tiver
  expirado, a página de pagamento gera um na hora.
- O Mercado Pago avisa o pagamento pelo webhook. O sistema **consulta o pagamento
  na API** (não confia no aviso), confere referência e valor, e dá baixa.
- Se a API estiver fora do ar nessa hora, o aviso fica guardado e a rotina tenta
  de novo de hora em hora, por até 3 dias. Também dá para reprocessar pelo admin
  (Evento webhooks).
- Estorno volta a cobrança para pendente; Pix cancelado ou expirado libera um novo.
- O token de cada negócio vale 180 dias e a rotina renova antes de vencer.
- O aluno (ou o responsável) precisa ter **e-mail**: o Mercado Pago exige o e-mail
  do pagador para gerar o Pix.

## Configurar (uma vez, como dono do Mensalize)

1. Crie uma aplicação em https://www.mercadopago.com.br/developers/panel/app
   (produto: pagamentos online / Checkout API).
2. Em **URLs de redirecionamento**, cadastre
   `https://SEU-DOMINIO/integracoes/mercadopago/retorno/`.
3. Em **Webhooks**, cadastre `https://SEU-DOMINIO/webhooks/mercadopago/`,
   marque o evento **Pagamentos** e copie a **assinatura secreta**.
4. Preencha no `.env`: `MERCADOPAGO_CLIENT_ID`, `MERCADOPAGO_CLIENT_SECRET`,
   `MERCADOPAGO_WEBHOOK_SECRET`, `URL_PUBLICA` e `CHAVE_CRIPTOGRAFIA`.

## Testar no seu computador

O Mercado Pago só aceita endereços **HTTPS públicos**. Use um túnel e coloque a
URL dele em `URL_PUBLICA` (e nas URLs do passo 2 e 3 acima):

    ngrok http 8000          # ou: cloudflared tunnel --url http://localhost:8000

Use sempre **usuários de teste** do painel (um vendedor e um comprador), nunca a
sua conta de verdade: conecte o vendedor no Mensalize e pague com o comprador.

Para conferir a integração contra a API de verdade (gera um Pix, consulta o
pagamento e processa um webhook dele, desfazendo tudo no banco no final):

    python manage.py testar_mercadopago --organizacao SLUG-DO-NEGOCIO
    # ou, sem passar pelo botão de conexão, com o token do vendedor de teste:
    MERCADOPAGO_TOKEN_TESTE=APP_USR-... python manage.py testar_mercadopago

No ambiente de testes o Pix fica **pendente** (não dá para pagar um Pix de
teste); a baixa automática só acontece com pagamento aprovado.
