import sentry_sdk

from .models import Organizacao


class OrganizacaoMiddleware:
    """Coloca em request.organizacao a organização do usuário logado.

    No MVP cada usuário tem uma organização; trocar entre várias fica para depois.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.organizacao = None
        if request.user.is_authenticated:
            request.organizacao = Organizacao.objects.filter(membros__usuario=request.user).first()
            # Só os números: no Sentry dá para ver quem foi afetado sem enviar nome nem e-mail
            sentry_sdk.set_user({"id": request.user.pk})
            if request.organizacao:
                sentry_sdk.set_tag("organizacao", request.organizacao.pk)
        return self.get_response(request)
