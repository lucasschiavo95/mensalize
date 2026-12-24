"""Chave Pix do próprio negócio, na cobrança de quem não usa o Mercado Pago."""

from datetime import date, timedelta
from unittest.mock import patch
from urllib.parse import unquote

import requests
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.organizacoes.chave_pix import tipo, validar
from apps.organizacoes.models import Membro, Organizacao

from .lembretes import montar_email
from .models import Cobranca
from .services import gerar_cobrancas
from .tests import criar_org
from .tests_mercadopago import conectar


class ValidarTest(SimpleTestCase):
    def test_chaves_validas(self):
        for chave in (
            "529.982.247-25",
            "52998224725",
            "11.222.333/0001-81",
            "11222333000181",
            "12.ABC.345/01DE-35",  # CNPJ com letras (exemplo da Receita Federal)
            "(11) 98765-4321",
            "+55 11 98765-4321",
            "marina@example.com",
            "123e4567-e89b-12d3-a456-426614174000",
        ):
            with self.subTest(chave):
                validar(chave)

    def test_tipo(self):
        for chave, esperado in (("52998224725", "CPF"), ("52998224726", "celular"), ("529.982.247-26", "")):
            self.assertEqual(tipo(chave), esperado)  # só números, sem ser CPF: resta avisar que leu como celular

    def test_erros_de_digitacao(self):
        for chave in (
            "529.982.247-26",
            "111.111.111-11",
            "11.222.333/0001-82",
            "00.000.000/0000-00",
            "12.ABC.345/01DE-36",
            "98765-4321",
            "11222333000190",  # só o primeiro dígito verificador errado
            "(11) 3333-4444",
            "(11) 33333-4444",
            "marina@",
            "123e4567-e89b-12d3-a456-42661417400",
            "minha chave",
            "٥٢٩٩٨٢٢٤٧٢٥",
        ):
            with self.subTest(chave), self.assertRaises(ValidationError):
                validar(chave)


class Base(TestCase):
    CHAVE = "marina@example.com"

    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()
        self.client.force_login(self.user)

    def com_chave(self):
        Organizacao.objects.filter(pk=self.org.pk).update(chave_pix=self.CHAVE)
        self.c.refresh_from_db()


class SalvarTest(Base):
    def salvar(self, chave):
        resp = self.client.post(reverse("chave_pix_salvar"), {"chave_pix": chave}, follow=True)
        self.org.refresh_from_db()
        return resp

    def test_salva_e_remove(self):
        self.assertContains(self.salvar("  (11)  98765-4321 "), "Chave Pix salva (celular): (11) 98765-4321")
        self.assertEqual(self.org.chave_pix, "(11) 98765-4321")
        self.assertContains(self.salvar(""), "Chave Pix removida")
        self.assertEqual(self.org.chave_pix, "")

    def test_chave_errada_mantem_a_anterior_e_o_que_foi_digitado(self):
        self.salvar(self.CHAVE)
        resp = self.salvar("529.982.247-26")
        self.assertContains(resp, "Confira a chave")
        self.assertContains(resp, 'value="529.982.247-26"')
        self.assertEqual(self.org.chave_pix, self.CHAVE)

    def test_so_o_dono(self):
        Membro.objects.filter(usuario=self.user).update(papel="admin")
        self.assertEqual(self.salvar(self.CHAVE).status_code, 403)
        self.assertEqual(self.org.chave_pix, "")
        self.assertNotContains(self.client.get(reverse("configuracoes")), "Sua chave Pix")

    def test_nao_muda_a_de_outro_negocio(self):
        org_b = criar_org("B")[0]
        self.salvar(self.CHAVE)
        org_b.refresh_from_db()
        self.assertEqual(org_b.chave_pix, "")


class NaCobrancaTest(Base):
    def whatsapp(self):
        return unquote(self.client.get(reverse("cobrancas_lista")).content.decode())

    def test_whatsapp(self):
        self.com_chave()
        texto = self.whatsapp()
        self.assertIn(f"\n\nChave Pix: {self.CHAVE}\nPara copiar a chave: http://testserver/pagar/", texto)

    def test_com_mercado_pago_a_mensagem_leva_so_o_pix_automatico(self):
        self.com_chave()
        conectar(self.org)
        texto = self.whatsapp()
        self.assertIn("Para pagar via Pix: http", texto)
        self.assertNotIn("Chave Pix:", texto)

    def test_pagina_de_pagamento(self):
        url = reverse("pagar", args=[self.c.token_publico])
        self.assertNotContains(self.client.get(url), "Copiar chave Pix")
        self.com_chave()
        resp = self.client.get(url)
        # Em texto, e não num campo, que cortaria a chave aleatória (36 letras) no celular
        self.assertContains(resp, f">{self.CHAVE}</p>")
        self.assertContains(resp, 'data-copiar="pix"')
        self.assertContains(resp, "Copiar chave Pix")
        Cobranca.objects.update(status="paga")
        self.assertNotContains(self.client.get(url), self.CHAVE)

    @patch("apps.financeiro.gateways.mercadopago.requests.post", side_effect=requests.ConnectionError())
    def test_mercado_pago_fora_do_ar_mostra_a_chave(self, _):
        conectar(self.org)
        self.matricula.aluno.email = "a@example.com"
        self.matricula.aluno.save()
        url = reverse("pagar", args=[self.c.token_publico])
        self.assertContains(self.client.get(url), "Não deu para gerar o código Pix agora")
        self.com_chave()
        self.assertContains(self.client.get(url), "Copiar chave Pix")

    def email(self, tem_pix=False):
        c = Cobranca.objects.select_related("organizacao", "matricula__aluno").get()
        return montar_email(c, "antes", date(2026, 12, 8), "https://x.com", tem_pix).body

    def test_email(self):
        self.assertNotIn("Chave Pix", self.email())
        self.com_chave()
        self.assertIn(f"Chave Pix: {self.CHAVE}\nPara copiar a chave, abra: https://x.com/pagar/", self.email())
        self.assertNotIn("Chave Pix", self.email(tem_pix=True))

    def test_email_so_chama_pelo_nome_quem_e_responsavel(self):
        """Sem responsável no cadastro, não se sabe se o e-mail é do aluno ou da mãe dele."""
        self.assertTrue(self.email().startswith("Olá!\n"))
        self.matricula.aluno.responsavel_nome = "Carla"
        self.matricula.aluno.save()
        self.assertTrue(self.email().startswith("Olá, Carla!\n"))


class PainelTest(Base):
    def test_convite_some_quando_ha_chave_ou_mercado_pago(self):
        convite = "Cadastre sua chave Pix:"
        self.assertContains(self.client.get("/"), convite)
        self.com_chave()
        self.assertNotContains(self.client.get("/"), convite)
        Organizacao.objects.update(chave_pix="")
        with override_settings(MERCADOPAGO_CLIENT_ID="1", MERCADOPAGO_CLIENT_SECRET="2"):
            self.assertNotContains(self.client.get("/"), convite)  # o convite é o do Mercado Pago

    def test_divida_do_mes_passado_aparece_e_a_mais_antiga_vem_primeiro(self):
        hoje = timezone.localdate()
        Cobranca.objects.all().delete()
        for i in range(12):  # 12 em atraso, a lista do painel mostra 10
            vencimento = hoje - timedelta(days=35 * (i + 1))
            Cobranca.objects.create(
                organizacao=self.org,
                matricula=self.matricula,
                competencia=vencimento.replace(day=1),
                vencimento=vencimento,
                valor_centavos=10000,
            )
        Cobranca.objects.create(
            organizacao=self.org,
            matricula=self.matricula,
            competencia=date(2050, 1, 1),
            vencimento=hoje,  # vence hoje: ainda não está em atraso
            valor_centavos=5000,
        )
        resp = self.client.get("/")
        resumo = resp.context["resumo"]
        self.assertEqual((resumo["atrasado"], resumo["a_vencer"], resumo["inadimplentes"]), (120000, 5000, 1))
        self.assertContains(resp, "Em atraso · 1 aluno<")
        self.assertEqual(resp.context["vencidas"][0].vencimento, hoje - timedelta(days=35 * 12))
        lista = self.client.get(reverse("cobrancas_lista"), {"status": "vencidas"}).context["cobrancas"]
        self.assertEqual(next(iter(lista)).vencimento, hoje - timedelta(days=35 * 12))


class SessaoTest(Base):
    def test_cada_uso_renova_o_prazo(self):
        cookie = self.client.get("/").cookies["sessionid"]
        self.assertEqual(cookie["max-age"], 60 * 24 * 3600)
