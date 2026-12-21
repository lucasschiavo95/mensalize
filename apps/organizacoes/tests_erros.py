"""Páginas de erro em português, com a cara do sistema (em produção, DEBUG=False)."""

from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.views.defaults import bad_request, permission_denied, server_error


class PaginasDeErroTest(TestCase):
    def test_404(self):
        resp = self.client.get("/nao-existe/")
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "Página não encontrada", status_code=404)
        self.assertContains(resp, 'lang="pt-br"', status_code=404)
        self.assertContains(resp, "app.css", status_code=404)

    def test_link_de_pagamento_que_nao_existe(self):
        resp = self.client.get("/pagar/token-que-nao-existe/")
        self.assertContains(resp, "peça um link novo a quem fez a cobrança", status_code=404)

    def test_500_sem_contexto(self):
        # A 500 é montada sem usuário nem organização: não pode depender deles
        resp = server_error(RequestFactory().get("/"))
        self.assertEqual(resp.status_code, 500)
        self.assertIn("Algo deu errado do nosso lado", resp.content.decode())

    def test_403_e_400(self):
        request = RequestFactory().get("/")
        self.assertIn("Acesso negado", permission_denied(request, Exception()).content.decode())
        self.assertIn("Não deu para abrir esta página", bad_request(request, Exception()).content.decode())

    def test_formulario_expirado(self):
        cliente = Client(enforce_csrf_checks=True)
        resp = cliente.post(reverse("login"), {"username": "x", "password": "y"})
        self.assertContains(resp, "O formulário expirou", status_code=403)
