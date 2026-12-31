from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from apps.alunos import views as alunos
from apps.alunos import views_importacao as importacao
from apps.financeiro import views as financeiro
from apps.financeiro import views_dados as dados
from apps.financeiro import views_mercadopago as mp
from apps.organizacoes import views as org
from apps.organizacoes.forms import AlterarSenhaForm

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("entrar/", org.EntrarView.as_view(), name="login"),
    path("sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("senha/esqueci/", org.EsqueciSenhaView.as_view(), name="password_reset"),
    path("senha/esqueci/enviado/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path("senha/nova/<uidb64>/<token>/", org.NovaSenhaView.as_view(), name="password_reset_confirm"),
    path("senha/nova/pronto/", auth_views.PasswordResetCompleteView.as_view(), name="password_reset_complete"),
    path("senha/alterar/", auth_views.PasswordChangeView.as_view(form_class=AlterarSenhaForm), name="password_change"),
    path("senha/alterar/pronto/", auth_views.PasswordChangeDoneView.as_view(), name="password_change_done"),
    path("cadastro/", org.cadastro, name="cadastro"),
    path("comecar/", org.onboarding, name="onboarding"),
    path("", org.inicio, name="dashboard"),
    path("ajuda/", org.ajuda, name="ajuda"),
    path("termos/", org.termos, name="termos"),
    path("privacidade/", org.privacidade, name="privacidade"),
    path("alunos/", alunos.alunos_lista, name="alunos_lista"),
    path("alunos/novo/", alunos.aluno_form, name="aluno_novo"),
    path("alunos/importar/", importacao.alunos_importar, name="alunos_importar"),
    path("alunos/importar/desfazer/", importacao.alunos_importar_desfazer, name="alunos_importar_desfazer"),
    path("alunos/<int:pk>/", alunos.aluno_detalhe, name="aluno_detalhe"),
    path("alunos/<int:pk>/editar/", alunos.aluno_form, name="aluno_editar"),
    path("alunos/<int:pk>/excluir/", alunos.aluno_excluir, name="aluno_excluir"),
    path("matriculas/<int:pk>/editar/", alunos.matricula_editar, name="matricula_editar"),
    path("matriculas/<int:pk>/<str:acao>/", alunos.matricula_acao, name="matricula_acao"),
    path("planos/", alunos.planos_lista, name="planos_lista"),
    path("planos/<int:pk>/editar/", alunos.plano_editar, name="plano_editar"),
    path("cobrancas/", financeiro.cobrancas_lista, name="cobrancas_lista"),
    path("cobrancas/<int:pk>/linha/", financeiro.cobranca_linha, name="cobranca_linha"),
    path("cobrancas/<int:pk>/baixa/", financeiro.cobranca_baixa, name="cobranca_baixa"),
    path("cobrancas/<int:pk>/desfazer-baixa/", financeiro.cobranca_desfazer_baixa, name="cobranca_desfazer_baixa"),
    path("cobrancas/<int:pk>/editar/", financeiro.cobranca_editar, name="cobranca_editar"),
    path("cobrancas/<int:pk>/reabrir/", financeiro.cobranca_reabrir, name="cobranca_reabrir"),
    path("cobrancas/<int:pk>/cancelar/", financeiro.cobranca_cancelar, name="cobranca_cancelar"),
    path("pagar/<str:token>/", financeiro.pagar, name="pagar"),
    path("pagar/<str:token>/situacao/", financeiro.pagar_situacao, name="pagar_situacao"),
    path("configuracoes/", mp.configuracoes, name="configuracoes"),
    path("configuracoes/dados/", dados.dados_baixar, name="dados_baixar"),
    path("configuracoes/encerrar/", dados.conta_encerrar, name="conta_encerrar"),
    path("configuracoes/chave-pix/", mp.chave_pix_salvar, name="chave_pix_salvar"),
    path("configuracoes/lembretes/", mp.lembretes_alternar, name="lembretes_alternar"),
    path("integracoes/mercadopago/conectar/", mp.mp_conectar, name="mp_conectar"),
    path("integracoes/mercadopago/retorno/", mp.mp_retorno, name="mp_retorno"),
    path("integracoes/mercadopago/desconectar/", mp.mp_desconectar, name="mp_desconectar"),
    path("webhooks/mercadopago/", mp.webhook_mercadopago, name="webhook_mercadopago"),
]
