from django import forms

from .models import Aluno, Matricula, Plano


class AlunoForm(forms.ModelForm):
    class Meta:
        model = Aluno
        fields = ["nome", "telefone", "email", "responsavel_nome", "responsavel_telefone", "responsavel_email", "ativo"]
        help_texts = {"responsavel_email": "Usado no Pix. Se vazio, usa o e-mail do aluno."}


class PlanoForm(forms.ModelForm):
    valor = forms.DecimalField(label="Valor mensal (R$)", max_digits=10, decimal_places=2, min_value=0)

    class Meta:
        model = Plano
        fields = ["nome", "ativo"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["valor"].initial = self.instance.valor_centavos / 100

    def save(self, commit=True):
        self.instance.valor_centavos = int(self.cleaned_data["valor"] * 100)
        return super().save(commit)


class MatriculaForm(forms.ModelForm):
    class Meta:
        model = Matricula
        fields = ["plano", "dia_vencimento", "desconto_centavos", "inicio"]
        widgets = {"inicio": forms.DateInput(attrs={"type": "date"})}
        labels = {"desconto_centavos": "Desconto (centavos)"}

    def __init__(self, *args, organizacao, **kwargs):
        super().__init__(*args, **kwargs)
        # Só deixa escolher planos da própria organização
        self.fields["plano"].queryset = Plano.objects.da(organizacao).filter(ativo=True)


class MatriculaEditarForm(forms.ModelForm):
    """Edição de matrícula: muda só as próximas cobranças, nunca as já geradas."""

    class Meta:
        model = Matricula
        fields = ["plano", "dia_vencimento", "desconto_centavos", "fim"]
        widgets = {"fim": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        labels = {"desconto_centavos": "Desconto (centavos)", "fim": "Termina em (opcional)"}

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
