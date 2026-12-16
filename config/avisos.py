"""Aviso de erro por e-mail, no lugar de um serviço como o Sentry.

Em produção (DEBUG=False), todo erro registrado no log (página com erro 500,
etapa da rotina que falhou, token do Mercado Pago que não renovou) manda um
e-mail para settings.ADMINS com o traceback e os dados da requisição.

Três proteções em cima do AdminEmailHandler do Django:

- o mesmo erro (mesmo tipo de exceção, no mesmo arquivo e linha) manda no máximo
  um e-mail a cada INTERVALO, para um bug que acontece em toda página não lotar
  a caixa de entrada;
- se o próprio envio falhar (servidor de e-mail fora do ar), o erro do envio não
  derruba a página nem a rotina: vai só para o log;
- o relatório lista as configurações, e o Django só esconde as que têm nome de
  segredo em inglês (KEY, SECRET, PASS...). FiltroDeSegredos esconde também as em
  português, como CHAVE_CRIPTOGRAFIA, que abre os tokens do Mercado Pago.
"""

import hashlib
import re

from django.core.cache import cache
from django.utils.log import AdminEmailHandler
from django.views.debug import SafeExceptionReporterFilter


class FiltroDeSegredos(SafeExceptionReporterFilter):
    hidden_settings = re.compile("API|AUTH|TOKEN|KEY|SECRET|PASS|SIGNATURE|HTTP_COOKIE|CHAVE|SENHA", flags=re.I)


INTERVALO = 10 * 60  # segundos


def origem(record) -> str:
    """Identifica "o mesmo erro": onde a exceção aconteceu, ou a mensagem do log."""
    if record.exc_info and record.exc_info[2]:
        tb = record.exc_info[2]
        while tb.tb_next:
            tb = tb.tb_next
        return f"{record.exc_info[0].__name__}:{tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}"
    # Sem exceção: a mensagem antes de preencher os valores (ex.: "Não foi possível
    # renovar o token de %s"), para contar como um erro só para todos os negócios
    return f"{record.name}:{record.msg}"


class AvisoDeErroPorEmail(AdminEmailHandler):
    def emit(self, record):
        try:
            if self._ja_avisado(record):
                return
            super().emit(record)
        except Exception:
            self.handleError(record)  # escreve no log, sem interromper quem registrou o erro

    def _ja_avisado(self, record) -> bool:
        chave = "aviso-erro:" + hashlib.sha256(origem(record).encode()).hexdigest()[:40]
        try:
            return not cache.add(chave, 1, timeout=INTERVALO)
        except Exception:
            return False  # sem cache (ex.: banco fora do ar): melhor avisar a mais do que não avisar
