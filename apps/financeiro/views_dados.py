from django.contrib import messages
from django.contrib.auth import authenticate, logout
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.alunos.models import Aluno
from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.models import Membro

from . import dados
from .models import Cobranca, ContaMercadoPago


def eh_dono(request) -> bool:
    return Membro.objects.filter(
        organizacao=request.organizacao, usuario=request.user, papel=Membro.Papel.DONO
    ).exists()


@require_GET
@requer_organizacao
def dados_baixar(request):
    if not eh_dono(request):
        raise PermissionDenied
    nome = f"mensalize-{request.organizacao.slug}-{timezone.localdate():%Y-%m-%d}.zip"
    return HttpResponse(
        dados.exportar(request.organizacao),
        content_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"},
    )


@requer_organizacao
def conta_encerrar(request):
    """Apaga o negócio e a conta de quem pediu. Exige a senha: não tem volta."""
    if not eh_dono(request):
        raise PermissionDenied
    org, erro = request.organizacao, ""
    if request.method == "POST":
        # Pelo authenticate, e não check_password, para valer o limite de tentativas do login
        usuario = authenticate(
            request, username=request.user.get_username(), password=request.POST.get("senha", "").replace("\x00", "")
        )
        if usuario == request.user:
            logout(request)
            dados.apagar_organizacao(org)
            # Quem é da equipe (acessa o admin) ou participa de outro negócio continua com a conta
            if not usuario.is_staff and not usuario.membros.exists():
                usuario.delete()
            messages.success(request, "Conta encerrada. Os dados do seu negócio foram apagados.")
            return redirect("login")
        erro = "Senha incorreta. Nada foi apagado."
    return render(
        request,
        "financeiro/conta_encerrar.html",
        {
            "erro": erro,
            "alunos": Aluno.objects.da(org).count(),
            "cobrancas": Cobranca.objects.da(org).count(),
            "tem_mercadopago": ContaMercadoPago.objects.filter(organizacao=org).exists(),
        },
    )
