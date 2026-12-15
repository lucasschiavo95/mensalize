from django.contrib import admin

from .models import Cobranca, EventoWebhook, Notificacao


@admin.register(Cobranca)
class CobrancaAdmin(admin.ModelAdmin):
    list_display = ["matricula", "competencia", "valor_centavos", "vencimento", "status", "organizacao"]
    list_filter = ["status", "organizacao"]
    date_hierarchy = "vencimento"


@admin.register(EventoWebhook)
class EventoWebhookAdmin(admin.ModelAdmin):
    list_display = ["gateway_event_id", "recebido_em", "processado_em", "erro"]
    readonly_fields = ["payload"]


admin.site.register(Notificacao)
