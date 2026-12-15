from django.contrib import admin

from .gateways.base import GatewayErro
from .models import Cobranca, ContaMercadoPago, EventoWebhook, Notificacao
from .services import processar_evento_webhook


@admin.register(Cobranca)
class CobrancaAdmin(admin.ModelAdmin):
    list_display = ["matricula", "competencia", "valor_centavos", "vencimento", "status", "organizacao"]
    list_filter = ["status", "organizacao"]
    date_hierarchy = "vencimento"


@admin.register(EventoWebhook)
class EventoWebhookAdmin(admin.ModelAdmin):
    list_display = ["gateway_event_id", "gateway", "recebido_em", "processado_em", "erro"]
    list_filter = ["gateway", ("processado_em", admin.EmptyFieldListFilter)]
    readonly_fields = ["payload"]
    actions = ["reprocessar"]

    @admin.action(description="Reprocessar eventos selecionados")
    def reprocessar(self, request, queryset):
        ok = 0
        for evento in queryset.filter(processado_em__isnull=True):
            try:
                processar_evento_webhook(evento.pk)
                ok += 1
            except GatewayErro as e:
                self.message_user(request, f"{evento}: {e}", level="error")
        self.message_user(request, f"{ok} evento(s) processado(s).")


@admin.register(ContaMercadoPago)
class ContaMercadoPagoAdmin(admin.ModelAdmin):
    # Os tokens nunca aparecem no admin
    list_display = ["organizacao", "mp_user_id", "live_mode", "expira_em", "conectado_em"]
    fields = ["organizacao", "mp_user_id", "live_mode", "expira_em", "conectado_em"]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False


@admin.register(Notificacao)
class NotificacaoAdmin(admin.ModelAdmin):
    list_display = ["cobranca", "tipo", "destinatario", "enviado_em", "tentativas", "erro"]
    list_filter = ["tipo", "canal"]
    search_fields = ["destinatario", "cobranca__matricula__aluno__nome"]
    readonly_fields = [f.name for f in Notificacao._meta.fields]
