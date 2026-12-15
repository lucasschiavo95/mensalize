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
