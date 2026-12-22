"""Contrato comum dos gateways de pagamento.

O resto do sistema só conhece estes tipos; trocar ou adicionar um gateway
(ex.: Asaas) é implementar a mesma interface.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class GatewayErro(Exception):
    """Falha ao falar com o gateway. A mensagem pode ser mostrada a quem cobra."""


class PixNaoConfigurado(GatewayErro):
    """O negócio ainda não conectou um gateway: não há Pix para gerar."""


class PixJaPago(GatewayErro):
    """Tentou cancelar um Pix que já foi pago. Leva a situação consultada no gateway."""

    def __init__(self, mensagem, situacao):
        super().__init__(mensagem)
        self.situacao = situacao


@dataclass
class PixGerado:
    gateway_id: str
    copia_cola: str
    qr_code_base64: str
    expira_em: datetime | None


@dataclass
class SituacaoPagamento:
    gateway_id: str
    status: str  # status original do gateway
    aprovado: bool
    estornado: bool
    cancelado: bool
    valor_centavos: int
    pago_em: datetime | None
    referencia_externa: str


class GatewayPagamento(Protocol):
    def criar_pix(self, cobranca) -> PixGerado: ...

    def consultar(self, gateway_id: str) -> SituacaoPagamento: ...

    def cancelar(self, gateway_id: str) -> None: ...
