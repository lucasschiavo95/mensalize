from django.shortcuts import get_object_or_404, redirect, render

from apps.organizacoes.decorators import requer_organizacao

from .forms import AlunoForm, MatriculaForm, PlanoForm
from .models import Aluno, Plano


@requer_organizacao
def alunos_lista(request):
    alunos = Aluno.objects.da(request.organizacao)
    busca = request.GET.get("q", "").strip()
    if busca:
        alunos = alunos.filter(nome__icontains=busca)
    template = "alunos/_tabela.html" if request.htmx else "alunos/lista.html"
    return render(request, template, {"alunos": alunos, "busca": busca})


@requer_organizacao
def aluno_form(request, pk=None):
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk) if pk else None
    form = AlunoForm(request.POST or None, instance=aluno)
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        aluno = form.save()
        return redirect("aluno_detalhe", pk=aluno.pk)
    return render(request, "alunos/form.html", {"form": form, "aluno": aluno})


@requer_organizacao
def aluno_detalhe(request, pk):
    aluno = get_object_or_404(Aluno.objects.da(request.organizacao), pk=pk)
    form = MatriculaForm(request.POST or None, organizacao=request.organizacao)
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        form.instance.aluno = aluno
        form.save()
        return redirect("aluno_detalhe", pk=aluno.pk)
    matriculas = aluno.matriculas.select_related("plano")
    return render(request, "alunos/detalhe.html", {"aluno": aluno, "matriculas": matriculas, "form": form})


@requer_organizacao
def planos_lista(request):
    form = PlanoForm(request.POST or None)
    if form.is_valid():
        form.instance.organizacao = request.organizacao
        form.save()
        return redirect("planos_lista")
    planos = Plano.objects.da(request.organizacao)
    return render(request, "alunos/planos.html", {"planos": planos, "form": form})
