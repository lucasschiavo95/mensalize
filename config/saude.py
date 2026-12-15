import logging

from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse

logger = logging.getLogger(__name__)


class SaudeMiddleware:
    """GET /saude/: "ok" se o banco e o cache (Redis) respondem; senão, 503.

    Usado pelo Docker (healthcheck) para saber se o app está de pé. Fica antes
    de todos os middlewares: não redireciona para HTTPS nem exige o domínio
    em ALLOWED_HOSTS, porque quem pergunta é o próprio servidor, por HTTP.
    Não mostra detalhes do erro (só no log).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info != "/saude/":
            return self.get_response(request)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            cache.get("saude")
        except Exception:  # banco fora, Redis fora, senha errada...: qualquer falha é 503
            logger.exception("Verificação de saúde falhou")
            resposta = HttpResponse("indisponível", status=503, content_type="text/plain")
        else:
            resposta = HttpResponse("ok", content_type="text/plain")
        resposta["Cache-Control"] = "no-store"
        return resposta
