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
    menu = [
        ("alunos", "Alunos", reverse("alunos_lista")),
        ("planos", "Planos", reverse("planos_lista")),
        ("cobrancas", "Cobranças", reverse("cobrancas_lista")),
        ("configuracoes", "Configurações", reverse("configuracoes")),
    ]
    # No celular cabem 5 abas de ~70px: nomes curtos
    curtos = {"configuracoes": "Ajustes"}
    menu_celular = [("painel", "Painel", reverse("dashboard"), "Painel")] + [
        (nome, rotulo, url, curtos.get(nome, rotulo)) for nome, rotulo, url in menu
    ]
    atual = ""
    if request.path == "/":
        atual = "painel"
    else:
        for prefixo, nome in SECOES:
            if request.path.startswith(prefixo):
                atual = nome
                break
    return {"secao": atual, "menu": menu, "menu_celular": menu_celular}
