"""Link que abre o WhatsApp com a mensagem de cobrança pronta."""

from urllib.parse import quote

from django.urls import reverse

from apps.alunos import telefone

from .models import ContaMercadoPago
from .templatetags.dinheiro import reais


def tem_pix(organizacao) -> bool:
    """O negócio conectou o Mercado Pago (as cobranças saem com Pix)."""
    return ContaMercadoPago.objects.filter(organizacao=organizacao).exists()


def por_link_whatsapp(request, cobrancas) -> None:
    """Põe em cada cobrança o link_whatsapp que os templates mostram ("" se não há telefone)."""
    com_pix = tem_pix(request.organizacao)
    for c in cobrancas:
        c.link_whatsapp = _link(request, c, com_pix)


def _link(request, c, com_pix) -> str:
    aluno = c.matricula.aluno
    numero = telefone.digitos(aluno.telefone_cobranca)
    if not numero:
        return ""
    texto = f"Olá! A mensalidade de {aluno.nome} ({reais(c.valor_centavos)}) "
    texto += "venceu" if c.vencida else "vence"
    texto += f" em {c.vencimento:%d/%m}."
    pagina = request.build_absolute_uri(reverse("pagar", args=[c.token_publico]))
    chave = request.organizacao.chave_pix
    if com_pix:
        texto += " Para pagar via Pix: " + pagina
    elif chave:
        # O WhatsApp copia a mensagem inteira: a página tem o botão que copia só a chave
        texto += (
            f"\n\nChave Pix: {chave}\nPara copiar a chave: {pagina}\n\nDepois de pagar, mande o comprovante por aqui."
        )
    else:
        # Sem Pix, a página só diria para combinar o pagamento: melhor não mandar link
        texto += " Qualquer dúvida, é só responder esta mensagem."
    # 55 é o Brasil. Sempre entra: "digitos" já tirou o do país, e um 55 que sobrou é o DDD de Santa Maria (RS)
    return f"https://wa.me/55{numero}?text={quote(texto)}"
