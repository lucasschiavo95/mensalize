from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.db.models import Case, Count, IntegerField, Prefetch, Q, Sum, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.financeiro.models import Cobranca
from apps.financeiro.services import gerar_cobrancas, primeiro_vencimento, quando_gera
from apps.financeiro.templatetags.dinheiro import reais
from apps.financeiro.views import _link_whatsapp, tem_pix
from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.paginacao import paginar

from . import importacao
from .busca import normalizar
from .forms import AlunoForm, ImportarForm, MatriculaEditarForm, MatriculaForm, PlanoForm, PrimeiraMatriculaForm
from .models import Aluno, Matricula, Plano


@requer_organizacao
def alunos_lista(request):
    pendente_vencida = Q(
        matriculas__cobrancas__status=Cobranca.Status.PENDENTE,
        matriculas__cobrancas__vencimento__lt=timezone.localdate(),
    )
    alunos = (
        Aluno.objects.da(request.organizacao)
        .annotate(atrasado=Sum("matriculas__cobrancas__valor_centavos", filter=pendente_vencida, default=0))
        .prefetch_related(
            Prefetch(
                "matriculas",
                queryset=Matricula.objects.filter(status=Matricula.Status.ATIVA).select_related("plano"),
                to_attr="ativas",
            )
        )
        .order_by("nome", "pk")
    )
    busca = request.GET.get("q", "").strip()
    if busca:
        alunos = alunos.filter(nome_busca__contains=normalizar(busca))
    template = "alunos/_tabela.html" if request.htmx else "alunos/lista.html"
    importacao_recente = _ultima_importacao(request)
    if importacao_recente:
        importacao_recente["restantes"] = (
            Aluno.objects.da(request.organizacao).filter(pk__in=importacao_recente["ids"]).count()
        )
    contexto = {"alunos": paginar(request, alunos), "busca": busca, "importacao_recente": importacao_recente}
    return render(request, template, contexto)


@requer_organizacao
def alunos_importar(request):
    """Cola a lista, confere a prévia e só então importa. Sem estado guardado entre os
    passos: a importação relê a lista e confere que é a mesma que estava na prévia."""
    org = request.organizacao
    form = ImportarForm(request.POST or None)
    matricula_form = PrimeiraMatriculaForm(request.POST or None, organizacao=org, prefix="matricula")
    if not matricula_form.fields["plano"].queryset.exists():
        matricula_form = None
    linhas, conferido, lista_mudou = None, "", False
    if request.method == "POST" and form.is_valid() and (matricula_form is None or matricula_form.is_valid()):
        plano = matricula_form.cleaned_data["plano"] if matricula_form else None
        dia = matricula_form.cleaned_data["dia_vencimento"] if plano else None
        lista = form.cleaned_data["lista"]
        linhas = importacao.ler_lista(lista, Aluno.objects.da(org).values_list("nome", flat=True))
        conferido = importacao.conferencia(lista, plano.pk if plano else "", dia or "")
        if request.POST.get("acao") == "importar":
            if request.POST.get("conferido") == conferido:
                # Trava contra clique duplo (ou duas abas): o segundo envio da mesma lista não
                # importa de novo. No banco, o add espera o primeiro terminar; se ele falhar,
                # a trava some junto (a requisição inteira é uma transação).
                if not cache.add(_chave_importacao(org, conferido), True, timeout=TRAVA_IMPORTACAO):
                    messages.info(request, "Esta lista já foi importada.")
                    return redirect("alunos_lista")
                return _importar(request, linhas, plano, dia, conferido)
            lista_mudou = True
    entram = sum(1 for linha in linhas if linha.entra) if linhas else 0
    contexto = {
        "form": form,
        "matricula_form": matricula_form,
        "linhas": linhas,
        "grupos": [
            ([linha for linha in linhas or () if not linha.entra], "Ficam de fora"),
            ([linha for linha in linhas or () if linha.entra], "Entram"),
        ],
        "entram": entram,
        "fora": len(linhas) - entram if linhas else 0,
        "conferido": conferido,
        "lista_mudou": lista_mudou,
    }
    return render(request, "alunos/importar.html", contexto)


TRAVA_IMPORTACAO = 10 * 60  # segundos
PRAZO_DESFAZER = timedelta(hours=24)


def _chave_importacao(org, conferido):
    return f"importacao:{org.pk}:{conferido}"


def _ultima_importacao(request):
    """A última importação desta sessão, se ainda dá para desfazer: {"ids", "conferido", ...}."""
    dados = request.session.get("ultima_importacao")
    if not dados or dados.get("org") != request.organizacao.pk:
        return None
    if timezone.now() - datetime.fromisoformat(dados["quando"]) > PRAZO_DESFAZER:
        return None
    return dados


def _plural(n, singular, plural):
    return f"{n} {singular if n == 1 else plural}"


def _importar(request, linhas, plano, dia, conferido):
    org = request.organizacao
    hoje = timezone.localdate()
    criados, matriculas, ids = 0, [], []
    for linha in linhas:
        if not linha.entra:
            continue
        aluno = Aluno.objects.create(organizacao=org, nome=linha.nome, telefone=linha.telefone, email=linha.email)
        criados += 1
        ids.append(aluno.pk)
        if plano:
            matriculas.append(
                Matricula.objects.create(organizacao=org, aluno=aluno, plano=plano, dia_vencimento=dia, inicio=hoje).pk
            )
    fora = len(linhas) - criados
    if not criados:
        messages.info(request, "Nenhum aluno importado: todas as linhas têm problema.")
        return redirect("alunos_importar")
    texto = _plural(criados, "aluno importado.", "alunos importados.")
    if matriculas:
        gerar_cobrancas(matriculas=Matricula.objects.filter(pk__in=matriculas))
        vencimento = primeiro_vencimento(Matricula.objects.get(pk=matriculas[0]))
        texto += f" Matrícula em {plano}, vencimento dia {dia}: as primeiras cobranças (vencem {vencimento:%d/%m}) "
        if Cobranca.objects.filter(matricula_id__in=matriculas).exists():
            texto += "já estão em Cobranças, prontas para mandar."
        else:
            texto += f"aparecem em Cobranças em {quando_gera(vencimento):%d/%m}."
    if fora:
        texto += " " + _plural(fora, "linha com problema ficou de fora.", "linhas com problema ficaram de fora.")
    messages.success(request, texto)
    request.session["ultima_importacao"] = {
        "org": org.pk,
        "ids": ids,
        "conferido": conferido,
        "quando": timezone.now().isoformat(),
    }
    return redirect("alunos_lista")


@require_POST
@requer_organizacao
def alunos_importar_desfazer(request):
    """Apaga os alunos da última importação, enquanto nada deles foi pago nem tem Pix."""
    dados = _ultima_importacao(request)
    alunos = Aluno.objects.da(request.organizacao).filter(pk__in=dados["ids"]) if dados else Aluno.objects.none()
    if not alunos.exists():
        request.session.pop("ultima_importacao", None)
        messages.info(request, "Não há importação para desfazer.")
        return redirect("alunos_lista")
    cobrancas = Cobranca.objects.filter(matricula__aluno__in=alunos)
    if cobrancas.filter(Q(status=Cobranca.Status.PAGA) | ~Q(gateway_id="") | ~Q(pix_copia_cola="")).exists():
        request.session.pop("ultima_importacao", None)
        messages.error(
            request,
            "Não dá mais para desfazer a importação: já há cobrança paga ou Pix gerado para alunos dela. "
            "Para tirar alguém da lista, desative o aluno na ficha dele.",
        )
        return redirect("alunos_lista")
    n = alunos.count()
    cobrancas.delete()  # os lembretes enviados (Notificacao) vão junto
    Matricula.objects.filter(aluno__in=alunos).delete()
    alunos.delete()
    cache.delete(_chave_importacao(request.organizacao, dados["conferido"]))
    request.session.pop("ultima_importacao", None)
    messages.success(request, "Importação desfeita: " + _plural(n, "aluno removido.", "alunos removidos."))
    return redirect("alunos_importar")


@requer_organizacao
def aluno_form(request, pk=None):
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk) if pk else None
    form = AlunoForm(request.POST or None, instance=aluno)
    # Ao cadastrar, dá para já escolher o plano (se houver algum)
    matricula_form = None
    if aluno is None:
        matricula_form = PrimeiraMatriculaForm(
            request.POST or None, organizacao=request.organizacao, prefix="matricula"
        )
        if not matricula_form.fields["plano"].queryset.exists():
            matricula_form = None
    aluno_ok = form.is_valid()
    matricula_ok = matricula_form is None or matricula_form.is_valid()
    if aluno_ok and matricula_ok:
        form.instance.organizacao = request.organizacao
        novo = form.instance.pk is None
        plano = matricula_form.cleaned_data["plano"] if matricula_form else None
        # Aluno e matrícula entram juntos ou nenhum: a requisição inteira é uma transação
        # (ATOMIC_REQUESTS em config/settings.py)
        aluno = form.save()
        matricula = None
        if plano:
            matricula = Matricula.objects.create(
                organizacao=request.organizacao,
                aluno=aluno,
                plano=plano,
                dia_vencimento=matricula_form.cleaned_data["dia_vencimento"],
                inicio=timezone.localdate(),
            )
        if matricula:
            _avisar_primeira_cobranca(request, matricula, abertura=f"Cadastro e matrícula de {aluno.nome} feitos.")
        elif novo:
            messages.success(request, f"Cadastro de {aluno.nome} feito. Agora escolha o plano em Nova matrícula.")
        else:
            messages.success(request, "Dados do aluno atualizados.")
        return redirect("aluno_detalhe", pk=aluno.pk)
    return render(request, "alunos/form.html", {"form": form, "aluno": aluno, "matricula_form": matricula_form})


@requer_organizacao
def aluno_detalhe(request, pk):
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk)
    form = MatriculaForm(request.POST or None, organizacao=request.organizacao)
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        form.instance.aluno = aluno
        matricula = form.save()
        _avisar_primeira_cobranca(request, matricula)
        return redirect("aluno_detalhe", pk=aluno.pk)
    ordem_status = Case(
        When(status=Matricula.Status.ATIVA, then=Value(0)),
        When(status=Matricula.Status.PAUSADA, then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    matriculas = aluno.matriculas.select_related("plano").order_by(ordem_status, "-inicio")
    cobrancas = paginar(
        request,
        Cobranca.objects.da(request.organizacao)
        .filter(matricula__aluno=aluno)
        .select_related("matricula__aluno", "matricula__plano")
        .prefetch_related("notificacoes")
        .order_by("-vencimento", "-pk"),
    )
    com_pix = tem_pix(request.organizacao)
    for c in cobrancas:
        c.link_whatsapp = _link_whatsapp(request, c, com_pix)
    hoje = timezone.localdate()
    resumo = Cobranca.objects.filter(matricula__aluno=aluno).aggregate(
        em_aberto=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PENDENTE), default=0),
        atrasado=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PENDENTE, vencimento__lt=hoje), default=0),
        pago=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PAGA), default=0),
    )
    return render(
        request,
        "alunos/detalhe.html",
        {
            "aluno": aluno,
            "matriculas": matriculas,
            "form": form,
            "cobrancas": cobrancas,
            "resumo": resumo,
        },
    )


def _avisar_primeira_cobranca(request, matricula, abertura="Matrícula criada."):
    """Cria a primeira cobrança se já estiver no prazo e diz quando ela aparece."""
    if not matricula.aluno.ativo:
        messages.info(
            request, "Matrícula criada. O cadastro está inativo: nenhuma cobrança é gerada até ser reativado."
        )
        return
    gerar_cobrancas(matriculas=Matricula.objects.filter(pk=matricula.pk))
    vencimento = primeiro_vencimento(matricula)
    valor = reais(matricula.valor_mensal_centavos)
    if matricula.cobrancas.exists():
        messages.success(
            request,
            f"{abertura} A primeira cobrança ({valor}, vence {vencimento:%d/%m}) "
            "já está no histórico abaixo, pronta para mandar.",
        )
    else:
        messages.success(
            request,
            f"{abertura} A primeira cobrança ({valor}, vence {vencimento:%d/%m}) aparece aqui "
            f"em {quando_gera(vencimento):%d/%m}, {settings.DIAS_ANTECEDENCIA_COBRANCA} dias antes do vencimento.",
        )


def _matricula_da_org(request, pk):
    return get_object_or_404(Matricula.objects.da(request.organizacao).select_related("aluno", "plano"), pk=pk)


def _avisar_pendentes(request, matricula):
    n = matricula.cobrancas.filter(status=Cobranca.Status.PENDENTE).count()
    if n:
        messages.info(
            request,
            f"Esta matrícula ainda tem {n} cobrança(s) pendente(s). "
            "Se não forem ser cobradas, cancele-as no histórico abaixo.",
        )


@requer_organizacao
def matricula_editar(request, pk):
    matricula = _matricula_da_org(request, pk)
    if matricula.status == Matricula.Status.ENCERRADA:
        messages.error(request, "Matrícula encerrada não pode ser editada.")
        return redirect("aluno_detalhe", pk=matricula.aluno_id)
    form = MatriculaEditarForm(request.POST or None, instance=matricula, organizacao=request.organizacao)
    if form.is_valid():
        form.save()
        messages.success(request, "Matrícula atualizada. As mudanças valem para as próximas cobranças.")
        return redirect("aluno_detalhe", pk=matricula.aluno_id)
    return render(request, "alunos/matricula_form.html", {"form": form, "matricula": matricula})


ACOES_MATRICULA = {
    # ação: (status de origem permitidos, novo status, mensagem)
    "pausar": ({Matricula.Status.ATIVA}, Matricula.Status.PAUSADA, "Matrícula pausada: não gera novas cobranças."),
    "reativar": (
        {Matricula.Status.PAUSADA},
        Matricula.Status.ATIVA,
        "Matrícula reativada: volta a cobrar a partir de hoje.",
    ),
    "encerrar": (
        {Matricula.Status.ATIVA, Matricula.Status.PAUSADA},
        Matricula.Status.ENCERRADA,
        "Matrícula encerrada.",
    ),
}


@require_POST
@requer_organizacao
def matricula_acao(request, pk, acao):
    if acao not in ACOES_MATRICULA:
        raise Http404
    matricula = _matricula_da_org(request, pk)
    origens, novo, mensagem = ACOES_MATRICULA[acao]
    if matricula.status not in origens:
        messages.error(request, f"Não dá para {acao} uma matrícula {matricula.get_status_display().lower()}.")
        return redirect("aluno_detalhe", pk=matricula.aluno_id)
    matricula.status = novo
    if novo == Matricula.Status.ENCERRADA and not matricula.fim:
        matricula.fim = max(timezone.localdate(), matricula.inicio)
    matricula.save()
    messages.success(request, mensagem)
    if novo != Matricula.Status.ATIVA:
        _avisar_pendentes(request, matricula)
    return redirect("aluno_detalhe", pk=matricula.aluno_id)


@requer_organizacao
def planos_lista(request):
    form = PlanoForm(request.POST or None)
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        form.save()
        return redirect("planos_lista")
    planos = (
        Plano.objects.da(request.organizacao)
        .annotate(matriculas_ativas=Count("matriculas", filter=Q(matriculas__status=Matricula.Status.ATIVA)))
        .order_by("-ativo", "nome")
    )
    return render(request, "alunos/planos.html", {"planos": planos, "form": form})


@requer_organizacao
def plano_editar(request, pk):
    plano = get_object_or_404(Plano.objects.da(request.organizacao), pk=pk)
    valor_antes = plano.valor_centavos
    form = PlanoForm(request.POST or None, instance=plano)
    if form.is_valid():
        form.save()
        if plano.valor_centavos != valor_antes:
            messages.success(
                request, "Plano atualizado. O novo valor vale para as próximas cobranças; as já geradas não mudam."
            )
        else:
            messages.success(request, "Plano atualizado.")
        return redirect("planos_lista")
    ativas = plano.matriculas.filter(status=Matricula.Status.ATIVA).count()
    return render(request, "alunos/plano_form.html", {"form": form, "plano": plano, "ativas": ativas})
