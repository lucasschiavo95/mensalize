from django.conf import settings
from django.core.paginator import Page, Paginator


def paginar(request, queryset, parametro: str = "pagina") -> Page:
    """Página pedida em ?pagina=N. Número inválido vai para a 1ª; além do fim, para a última.

    O queryset precisa de ordem total (termine em "pk"), senão um item pode
    aparecer em duas páginas e outro em nenhuma.
    """
    return Paginator(queryset, settings.ITENS_POR_PAGINA).get_page(request.GET.get(parametro))
