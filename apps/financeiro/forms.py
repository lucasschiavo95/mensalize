from django import forms

from apps.alunos.campos import CampoReais
from apps.alunos.forms import conferir_data, em_reais


class CobrancaForm(forms.Form):
    """Correção de uma cobrança pendente, na própria linha da lista."""

    valor = CampoReais(label="Valor (R$)")
    vencimento = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, dados=None, *, cobranca):
        super().__init__(
            dados,
            auto_id=f"cobranca-{cobranca.pk}-%s",  # pode haver mais de uma linha aberta
            initial={"valor": em_reais(cobranca.valor_centavos), "vencimento": cobranca.vencimento},
        )
        self.fields["valor"].widget.attrs["autofocus"] = True

    def clean_valor(self):
        valor = self.cleaned_data["valor"]
        if not valor:
            raise forms.ValidationError("Para não cobrar, use Cancelar cobrança.")
        return valor

    def clean_vencimento(self):
        return conferir_data(self.cleaned_data["vencimento"])

    @property
    def valor_centavos(self):
        return int(self.cleaned_data["valor"] * 100)
