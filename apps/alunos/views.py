from django.conf import settings
from django.contrib import messages
from django.db.models import Case, Count, IntegerField, Prefetch, Q, Sum, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from apps.financeiro.dados import PixPagoAgora, excluir_aluno
from apps.financeiro.gateways.base import GatewayErro
from apps.financeiro.models import Cobranca
from apps.financeiro.services import (
    BaixaInvalida,
    gerar_cobrancas,
    primeiro_vencimento,
    quando_gera,
    salvar_matricula_editada,
)
from apps.financeiro.templatetags.dinheiro import reais
from apps.financeiro.whatsapp import por_link_whatsapp
from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.paginacao import paginar

from .busca import normalizar
from .forms import AlunoForm, MatriculaEditarForm, MatriculaForm, PlanoForm, primeira_matricula_form
from .models import Aluno, Matricula, Plano
from .views_importacao import importacao_recente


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
    alunos = paginar(request, alunos)
    contexto = {
        "alunos": alunos,
        "busca": busca,
        "comecando": not (alunos or busca),  # nenhum aluno ainda: a busca só atrapalha
        "importacao_recente": importacao_recente(request),
    }
    return render(request, template, contexto)


@requer_organizacao
def aluno_form(request, pk=None):
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk) if pk else None
    estava_inativo = aluno is not None and not aluno.ativo
    form = AlunoForm(request.POST or None, instance=aluno)
    # Ao cadastrar, dá para já escolher o plano (se houver algum)
    matricula_form = None if aluno else primeira_matricula_form(request.POST or None, request.organizacao)
    aluno_ok = form.is_valid()
    matricula_ok = matricula_form is None or matricula_form.is_valid()
    repetido = _aluno_repetido(request, form) if aluno_ok and matricula_ok else None
    if aluno_ok and matricula_ok and not repetido:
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
            falta = "escolha o plano em Nova matrícula" if _tem_plano(request) else "crie um plano para matricular"
            messages.success(request, f"Cadastro de {aluno.nome} feito. Agora {falta}.")
        elif estava_inativo and aluno.ativo:
            gerar_cobrancas(matriculas=aluno.matriculas.all())
            messages.success(request, "Aluno reativado: volta a cobrar a partir de hoje.")
        else:
            messages.success(request, "Dados do aluno atualizados.")
        return redirect("aluno_detalhe", pk=aluno.pk)
    contexto = {"form": form, "aluno": aluno, "matricula_form": matricula_form, "repetido": repetido}
    return render(request, "alunos/form.html", contexto)


def _tem_plano(request):
    return Plano.objects.da(request.organizacao).filter(ativo=True).exists()


def _aluno_repetido(request, form):
    """Quem já está cadastrado com o nome que a pessoa está cadastrando agora, ou None.

    Só avisa: há quem tenha o mesmo nome. O botão "Cadastrar mesmo assim" manda o nome
    avisado; se o nome mudou depois do aviso, confere de novo."""
    if form.instance.pk:
        return None
    nome = normalizar(form.cleaned_data["nome"])
    if request.POST.get("mesmo_nome") == nome:
        return None
    return Aluno.objects.da(request.organizacao).filter(nome_busca=nome).order_by("-ativo", "pk").first()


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
    por_link_whatsapp(request, cobrancas)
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
            "tem_plano": _tem_plano(request),
            "cobrancas": cobrancas,
            "resumo": resumo,
        },
    )


@requer_organizacao
def aluno_excluir(request, pk):
    """Mostra o que vai sumir e só apaga depois da confirmação."""
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk)
    if request.method == "POST":
        try:
            excluir_aluno(aluno)
        except (GatewayErro, BaixaInvalida, PixPagoAgora) as e:
            messages.error(request, str(e))
            return redirect("aluno_detalhe", pk=pk)
        messages.success(request, f"O cadastro de {aluno.nome} foi excluído, com o histórico de cobranças.")
        return redirect("alunos_lista")
    resumo = Cobranca.objects.filter(matricula__aluno=aluno).aggregate(
        cobrancas=Count("pk"),
        em_aberto=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PENDENTE), default=0),
        pago=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PAGA), default=0),
    )
    return render(request, "alunos/excluir.html", {"aluno": aluno, "matriculas": aluno.matriculas.count(), **resumo})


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
    n = matricula.cobrancas.pendentes().count()
    if n:
        messages.info(
            request,
            f"Esta matrícula ainda tem {n} {'cobrança pendente' if n == 1 else 'cobranças pendentes'}. "
            "Para não cobrar, toque em Editar, no histórico abaixo, e em Cancelar cobrança.",
        )


@requer_organizacao
def matricula_editar(request, pk):
    matricula = _matricula_da_org(request, pk)
    if matricula.status == Matricula.Status.ENCERRADA:
        messages.error(request, "Matrícula encerrada não pode ser editada.")
        return redirect("aluno_detalhe", pk=matricula.aluno_id)
    dia_antigo = matricula.dia_vencimento
    form = MatriculaEditarForm(request.POST or None, instance=matricula, organizacao=request.organizacao)
    if form.is_valid():
        mantida = salvar_matricula_editada(matricula, dia_antigo)
        texto = "Matrícula atualizada. As mudanças valem para as próximas cobranças."
        if mantida:
            texto = (
                f"Matrícula atualizada. A cobrança deste mês fica para {mantida.vencimento:%d/%m}, "
                f"e o dia {matricula.dia_vencimento} vale a partir do mês que vem."
            )
        messages.success(request, texto)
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
    if novo == Matricula.Status.ATIVA:
        gerar_cobrancas(matriculas=Matricula.objects.filter(pk=matricula.pk))
    else:
        _avisar_pendentes(request, matricula)
    return redirect("aluno_detalhe", pk=matricula.aluno_id)


@requer_organizacao
def planos_lista(request):
    form = PlanoForm(request.POST or None)
    aluno_pk = request.GET.get("aluno", "")
    aluno_pk = int(aluno_pk) if aluno_pk.isdecimal() and len(aluno_pk) < 19 else None
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        plano = form.save()
        # Veio da ficha de um aluno, que não tinha plano para escolher: volta para ela
        aluno = Aluno.objects.da(request.organizacao).filter(pk=aluno_pk).first() if aluno_pk else None
        if aluno:
            messages.success(request, f"Plano {plano.nome} criado. Agora escolha o plano em Nova matrícula.")
            return redirect("aluno_detalhe", pk=aluno.pk)
        messages.success(request, _plano_criado(request.organizacao, plano))
        return redirect("planos_lista")
    planos = (
        Plano.objects.da(request.organizacao)
        .annotate(matriculas_ativas=Count("matriculas", filter=Q(matriculas__status=Matricula.Status.ATIVA)))
        .order_by("-ativo", "nome")
    )
    return render(request, "alunos/planos.html", {"planos": planos, "form": form})


def _plano_criado(org, plano):
    """Aviso do plano novo. Para quem está começando, com o próximo passo."""
    if Matricula.objects.da(org).filter(status=Matricula.Status.ATIVA).exists():
        return f"Plano {plano.nome} criado."
    alunos = list(Aluno.objects.da(org).filter(ativo=True)[:2])
    if not alunos:
        url, passo = reverse("aluno_novo"), "cadastre um aluno"
    elif len(alunos) == 1:
        url, passo = reverse("aluno_detalhe", args=[alunos[0].pk]), f"matricule {alunos[0].nome}"
    else:
        url, passo = reverse("alunos_lista"), "matricule os alunos"
    return format_html(
        'Plano {} criado. Próximo passo: <a href="{}" class="font-medium underline">{}</a>.', plano.nome, url, passo
    )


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
