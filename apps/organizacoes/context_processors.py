"""Variáveis disponíveis em todos os templates."""

from django.urls import reverse

# Prefixo do endereço -> seção do menu que fica marcada
SECOES = (
    ("/alunos/", "alunos"),
    ("/matriculas/", "alunos"),
    ("/planos/", "planos"),
    ("/cobrancas/", "cobrancas"),
    ("/configuracoes/", "configuracoes"),
    ("/senha/alterar/", "configuracoes"),
    ("/integracoes/", "configuracoes"),
)


def secao(request):
    """Itens do menu e a seção atual, para marcar onde a pessoa está."""
    # O último é o nome no celular, onde cabem 5 abas de ~70px
    menu = [
        ("painel", "Painel", reverse("dashboard"), "Painel"),
        ("alunos", "Alunos", reverse("alunos_lista"), "Alunos"),
        ("planos", "Planos", reverse("planos_lista"), "Planos"),
        ("cobrancas", "Cobranças", reverse("cobrancas_lista"), "Cobranças"),
        ("configuracoes", "Configurações", reverse("configuracoes"), "Ajustes"),
    ]
    atual = ""
    if request.path == "/":
        atual = "painel"
    else:
        for prefixo, nome in SECOES:
            if request.path.startswith(prefixo):
                atual = nome
                break
    return {"secao": atual, "menu": menu}
