from decimal import Decimal

from django import forms
from django.utils import timezone

from .models import Aluno, Matricula, Plano


def em_reais(centavos: int) -> Decimal:
    """1050 -> Decimal("10.50"): sempre com os dois decimais no campo do formulário."""
    return Decimal(centavos).scaleb(-2)


class AlunoForm(forms.ModelForm):
    class Meta:
        model = Aluno
        fields = ["nome", "telefone", "email", "responsavel_nome", "responsavel_telefone", "responsavel_email", "ativo"]
        help_texts = {"responsavel_email": "Usado no Pix. Se vazio, usa o e-mail do aluno."}
        labels = {"email": "E-mail"}


class PlanoForm(forms.ModelForm):
    valor = forms.DecimalField(label="Valor mensal (R$)", max_digits=10, decimal_places=2, min_value=0)

    class Meta:
        model = Plano
        fields = ["nome", "ativo"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["valor"].initial = em_reais(self.instance.valor_centavos)

    def save(self, commit=True):
        self.instance.valor_centavos = int(self.cleaned_data["valor"] * 100)
        return super().save(commit)


class DescontoEmReaisMixin(forms.ModelForm):
    """Desconto digitado em reais; guardado em centavos (como todo dinheiro do sistema)."""

    desconto = forms.DecimalField(
        label="Desconto mensal (R$)", max_digits=10, decimal_places=2, min_value=0, required=False, initial=0
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["desconto"].initial = em_reais(self.instance.desconto_centavos)

    def clean(self):
        dados = super().clean()
        desconto = int((dados.get("desconto") or 0) * 100)
        plano = dados.get("plano")
        if plano and desconto > plano.valor_centavos:
            self.add_error("desconto", "O desconto não pode ser maior que o valor do plano.")
        self.instance.desconto_centavos = desconto
        return dados


LABELS_MATRICULA = {"dia_vencimento": "Dia do vencimento", "inicio": "Início"}


class MatriculaForm(DescontoEmReaisMixin):
    class Meta:
        model = Matricula
        fields = ["plano", "dia_vencimento", "desconto", "inicio"]
        widgets = {"inicio": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        labels = LABELS_MATRICULA
        help_texts = {"dia_vencimento": "De 1 a 28."}

    def __init__(self, *args, organizacao, **kwargs):
        super().__init__(*args, **kwargs)
        # Só deixa escolher planos da própria organização
        self.fields["plano"].queryset = Plano.objects.da(organizacao).filter(ativo=True)
        self.fields["inicio"].initial = timezone.localdate  # o mais comum: começa hoje


class MatriculaEditarForm(DescontoEmReaisMixin):
    """Edição de matrícula: muda só as próximas cobranças, nunca as já geradas."""

    class Meta:
        model = Matricula
        fields = ["plano", "dia_vencimento", "desconto", "fim"]
        widgets = {"fim": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        labels = {**LABELS_MATRICULA, "fim": "Termina em (opcional)"}
        help_texts = {"dia_vencimento": "De 1 a 28."}

    def __init__(self, *args, organizacao, **kwargs):
        super().__init__(*args, **kwargs)
        planos = Plano.objects.da(organizacao).filter(ativo=True)
        if self.instance.pk:
            # mantém na lista o plano atual, mesmo que tenha sido desativado
            planos = planos | Plano.objects.filter(pk=self.instance.plano_id)
        self.fields["plano"].queryset = planos.distinct()

    def clean_fim(self):
        fim = self.cleaned_data.get("fim")
        if fim and fim < self.instance.inicio:
            raise forms.ValidationError("O fim não pode ser antes do início da matrícula.")
        return fim
