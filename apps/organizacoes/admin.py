from django.contrib import admin

from .models import AceiteTermos, Membro, Organizacao


class MembroInline(admin.TabularInline):
    model = Membro
    extra = 0


@admin.register(Organizacao)
class OrganizacaoAdmin(admin.ModelAdmin):
    list_display = ["nome", "slug", "criado_em"]
    search_fields = ["nome", "slug"]
    inlines = [MembroInline]


@admin.register(AceiteTermos)
class AceiteTermosAdmin(admin.ModelAdmin):
    list_display = ["usuario", "versao", "aceito_em"]
    list_filter = ["versao"]
    readonly_fields = ["usuario", "versao", "aceito_em"]
