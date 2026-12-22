from django.test import RequestFactory, TestCase

from .models import Cobranca
from .tests import criar_org
from .whatsapp import por_link_whatsapp


class LinkWhatsappTest(TestCase):
    def setUp(self):
        self.org, _, self.matricula = criar_org("A")
        self.request = RequestFactory().get("/")
        self.request.organizacao = self.org

    def link(self, telefone):
        cobranca = Cobranca(organizacao=self.org, matricula=self.matricula, valor_centavos=14000)
        cobranca.vencimento = self.matricula.inicio
        self.matricula.aluno.responsavel_telefone = ""
        self.matricula.aluno.telefone = telefone
        por_link_whatsapp(self.request, [cobranca])
        return cobranca.link_whatsapp.partition("?")[0]

    def test_sempre_com_o_codigo_do_pais(self):
        for telefone, esperado in {
            "(11) 99999-0000": "https://wa.me/5511999990000",
            "+55 11 99999-0000": "https://wa.me/5511999990000",
            "011 99999-0000": "https://wa.me/5511999990000",
            # DDD 55 (Santa Maria, RS): não é o código do país
            "(55) 99999-0000": "https://wa.me/5555999990000",
            "+55 55 99999-0000": "https://wa.me/5555999990000",
        }.items():
            with self.subTest(telefone):
                self.assertEqual(self.link(telefone), esperado)

    def test_sem_telefone_valido_nao_tem_link(self):
        for telefone in ("", "99999-0000"):  # cadastro antigo, sem DDD: o link abriria outro número
            with self.subTest(telefone):
                self.assertEqual(self.link(telefone), "")
