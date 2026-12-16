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
        return self.get_response(request)
