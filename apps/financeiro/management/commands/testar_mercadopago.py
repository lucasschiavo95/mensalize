"""Testa a integração com o Mercado Pago contra a API de verdade.

Cria uma cobrança de teste, gera o Pix no Mercado Pago, consulta o pagamento e
roda o processamento do webhook com o pagamento real. Tudo o que for gravado no
banco é desfeito no final; no Mercado Pago fica um pagamento Pix pendente.

Use SEMPRE uma conta de teste (vendedor de teste) do Mercado Pago.

    # com um negócio já conectado pelo botão "Conectar com Mercado Pago":
    python manage.py testar_mercadopago --organizacao meu-negocio

    # ou com o Access Token do vendedor de teste numa variável de ambiente:
    MERCADOPAGO_TOKEN_TESTE=APP_USR-... python manage.py testar_mercadopago
"""

import os
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.financeiro.gateways.base import GatewayErro
from apps.financeiro.models import Cobranca, ContaMercadoPago, EventoWebhook
from apps.financeiro.services import criar_pix, gateway_da_organizacao, processar_evento_webhook
from apps.organizacoes.models import Organizacao


class _Desfazer(Exception):
    pass


class Command(BaseCommand):
    help = "Cria um Pix de teste no Mercado Pago e confere consulta e webhook (desfaz o que gravar)."

    def add_arguments(self, parser):
        parser.add_argument("--organizacao", help="slug de um negócio já conectado ao Mercado Pago")
        parser.add_argument(
            "--email-pagador",
            default="comprador-teste@exemplo.com",
            help="e-mail do pagador (use o do comprador de teste, se quiser)",
        )
        parser.add_argument("--valor", type=int, default=1000, help="valor em centavos (padrão: 1000 = R$ 10,00)")

    def handle(self, *args, **opts):
        try:
            with transaction.atomic():
                self._testar(opts)
                raise _Desfazer
        except _Desfazer:
            self.stdout.write("\nDados de teste removidos do banco.")

    def _passo(self, texto):
        self.stdout.write(f"\n» {texto}")

    def _ok(self, texto):
        self.stdout.write(self.style.SUCCESS(f"  OK  {texto}"))

    def _testar(self, opts):
        if opts["organizacao"]:
            org = Organizacao.objects.filter(slug=opts["organizacao"]).first()
            if not org or not ContaMercadoPago.objects.filter(organizacao=org).exists():
                raise CommandError("Negócio não encontrado ou sem Mercado Pago conectado.")
        else:
            token = os.environ.get("MERCADOPAGO_TOKEN_TESTE")
            if not token:
                raise CommandError("Informe --organizacao ou defina MERCADOPAGO_TOKEN_TESTE.")
            org = Organizacao.objects.create(nome="Teste Mercado Pago", slug=f"teste-mp-{timezone.now():%H%M%S%f}")
            conta = ContaMercadoPago(
                organizacao=org,
                mp_user_id=f"teste-{org.slug}",
                expira_em=timezone.now() + timedelta(days=170),
                live_mode=False,
            )
            conta.access_token = token
            conta.refresh_token = "sem-refresh"  # token avulso: não será renovado
            conta.save()

        self._passo("Criando cobrança de teste")
        plano = Plano.objects.create(organizacao=org, nome="Teste", valor_centavos=opts["valor"])
        aluno = Aluno.objects.create(organizacao=org, nome="Aluno Teste", responsavel_email=opts["email_pagador"])
        hoje = timezone.localdate()
        matricula = Matricula.objects.create(
            organizacao=org, aluno=aluno, plano=plano, dia_vencimento=min(hoje.day, 28), inicio=hoje
        )
        cobranca = Cobranca.objects.create(
            organizacao=org,
            matricula=matricula,
            competencia=hoje.replace(day=1),
            valor_centavos=opts["valor"],
            vencimento=hoje + timedelta(days=3),
        )
        self._ok(f"cobrança {cobranca.pk} de R$ {opts['valor'] / 100:.2f}")

        self._passo("1/3 Gerando o Pix no Mercado Pago (POST /v1/payments)")
        try:
            cobranca = criar_pix(cobranca.pk)
        except GatewayErro as e:
            raise CommandError(f"Falhou: {e} (detalhes da resposta no log acima)") from e
        self._ok(f"pagamento {cobranca.gateway_id} criado")
        self._ok(f"código copia e cola: {cobranca.pix_copia_cola[:40]}…")
        self._ok(f"QR Code em imagem: {'sim' if cobranca.pix_qr_code_base64 else 'NÃO'}")
        self._ok(f"válido até {timezone.localtime(cobranca.pix_expira_em):%d/%m/%Y %H:%M}")

        self._passo("2/3 Consultando o pagamento (GET /v1/payments/{id})")
        situacao = gateway_da_organizacao(org).consultar(cobranca.gateway_id)
        self._ok(f"status no Mercado Pago: {situacao.status}")
        self._ok(f"referência: {situacao.referencia_externa}  (esperado: cobranca:{cobranca.pk})")
        self._ok(f"valor: {situacao.valor_centavos} centavos  (esperado: {cobranca.valor_centavos})")
        if (
            situacao.referencia_externa != f"cobranca:{cobranca.pk}"
            or situacao.valor_centavos != cobranca.valor_centavos
        ):
            raise CommandError("Referência ou valor não conferem.")

        self._passo("3/3 Processando um webhook deste pagamento (como se o Mercado Pago avisasse)")
        evento = EventoWebhook.objects.create(
            gateway_event_id=f"mp:teste-{cobranca.gateway_id}",
            payload={"type": "payment", "data": {"id": cobranca.gateway_id}},
        )
        processar_evento_webhook(evento.pk)
        evento.refresh_from_db()
        cobranca.refresh_from_db()
        self._ok(f"evento processado; aviso: {evento.erro or 'nenhum'}")
        self._ok(f"cobrança no Mensalize: {cobranca.get_status_display()}")
        if situacao.status == "pending":
            self.stdout.write(
                "  (No ambiente de testes o Pix fica pendente: é o esperado. A baixa automática "
                "só acontece com um pagamento aprovado.)"
            )
        self.stdout.write(self.style.SUCCESS("\nIntegração respondeu como esperado."))
