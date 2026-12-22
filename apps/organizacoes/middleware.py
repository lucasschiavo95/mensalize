from django.views.defaults import bad_request

from .models import Organizacao


class CaractereNuloMiddleware:
    """Responde 400 a endereço com o caractere nulo (%00): ninguém digita isso, só robô
    procurando falha, e o PostgreSQL dá erro ao receber. Nos formulários, o Django já recusa."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if "\x00" in request.path_info or "%00" in request.META.get("QUERY_STRING", ""):
            return bad_request(request, None)
        return self.get_response(request)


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
