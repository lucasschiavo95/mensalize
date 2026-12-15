from django.contrib import admin

from .models import Aluno, Matricula, Plano


@admin.register(Aluno)
class AlunoAdmin(admin.ModelAdmin):
    list_display = ["nome", "organizacao", "telefone", "ativo"]
    list_filter = ["ativo", "organizacao"]
    search_fields = ["nome", "email", "telefone"]


@admin.register(Plano)
class PlanoAdmin(admin.ModelAdmin):
    list_display = ["nome", "organizacao", "valor_centavos", "ativo"]
    list_filter = ["organizacao"]


@admin.register(Matricula)
class MatriculaAdmin(admin.ModelAdmin):
    list_display = ["aluno", "plano", "dia_vencimento", "status", "organizacao"]
    list_filter = ["status", "organizacao"]
