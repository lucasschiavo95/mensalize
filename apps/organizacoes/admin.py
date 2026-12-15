from django.contrib import admin

from .models import Membro, Organizacao


class MembroInline(admin.TabularInline):
    model = Membro
    extra = 0


@admin.register(Organizacao)
class OrganizacaoAdmin(admin.ModelAdmin):
    list_display = ["nome", "slug", "criado_em"]
    search_fields = ["nome", "slug"]
    inlines = [MembroInline]
