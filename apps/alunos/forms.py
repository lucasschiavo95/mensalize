from decimal import Decimal

from django import forms
from django.utils import timezone

from . import importacao, telefone
from .campos import CampoReais
from .models import Aluno, Matricula, Plano
from .nomes import arrumar_nome


def em_reais(centavos: int) -> Decimal:
    """1050 -> Decimal("10.50"): sempre com os dois decimais no campo do formulário."""
    return Decimal(centavos).scaleb(-2)


def campo_telefone():
    return forms.TextInput(
        attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel", "placeholder": "(11) 99999-0000"}
    )


def sem_ativo_ao_criar(form):
    """Tudo nasce ativo: a caixa "ativo" só aparece ao editar."""
    if not form.instance.pk:
        del form.fields["ativo"]


class AlunoForm(forms.ModelForm):
    class Meta:
        model = Aluno
        fields = ["nome", "telefone", "email", "responsavel_nome", "responsavel_telefone", "responsavel_email", "ativo"]
        help_texts = {
            "telefone": "Com DDD. A cobrança no WhatsApp vai para este número, se não houver responsável.",
            "responsavel_nome": "Quem paga, se não for o próprio aluno.",
            "responsavel_telefone": "Se preenchido, a cobrança no WhatsApp vai para este número.",
            "responsavel_email": "Usado no Pix. Se vazio, usa o e-mail do aluno.",
            "ativo": "Aluno inativo não recebe cobranças.",
        }
        labels = {
            "email": "E-mail",
            "ativo": "Aluno ativo",
        }
        widgets = {"telefone": campo_telefone(), "responsavel_telefone": campo_telefone()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sem_ativo_ao_criar(self)
        for campo in ("telefone", "responsavel_telefone"):  # cadastros antigos, só com dígitos
            self.initial[campo] = telefone.formatar(self.initial.get(campo, ""))

    @property
    def campos_aluno(self):
        return [self[c] for c in ("nome", "telefone", "email")]

    @property
    def campos_responsavel(self):
        return [self[c] for c in ("responsavel_nome", "responsavel_telefone", "responsavel_email")]

    @property
    def abrir_responsavel(self):
        """Com algo preenchido ou com erro, os campos do responsável já aparecem abertos."""
        return any(campo.value() or campo.errors for campo in self.campos_responsavel)

    def _limpar_telefone(self, campo):
        valor = self.cleaned_data.get(campo, "")
        if not valor:
            return ""
        if not telefone.digitos(valor):
            raise forms.ValidationError("Digite o telefone com DDD, por exemplo (11) 99999-0000.")
        return telefone.formatar(valor)

    def clean_nome(self):
        return arrumar_nome(self.cleaned_data["nome"])

    def clean_responsavel_nome(self):
        return arrumar_nome(self.cleaned_data["responsavel_nome"])

    def clean_telefone(self):
        return self._limpar_telefone("telefone")

    def clean_responsavel_telefone(self):
        return self._limpar_telefone("responsavel_telefone")


class PrimeiraMatriculaForm(forms.Form):
    """Plano já no cadastro do aluno: poupa a ida à ficha para matricular.
    Opcional; a seção inteira diz isso, então os campos não levam "(opcional)"."""

    plano = forms.ModelChoiceField(queryset=Plano.objects.none(), required=False, empty_label="Escolher depois")
    dia_vencimento = forms.IntegerField(
        label="Dia do vencimento", min_value=1, max_value=28, required=False, help_text="De 1 a 28."
    )

    def __init__(self, *args, organizacao, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plano"].queryset = Plano.objects.da(organizacao).filter(ativo=True)
        self.fields["dia_vencimento"].initial = min(timezone.localdate().day, 28)
        for campo in self.fields.values():
            campo.sem_marca_opcional = True

    def clean(self):
        dados = super().clean()
        if dados.get("plano") and not dados.get("dia_vencimento") and "dia_vencimento" not in self.errors:
            self.add_error("dia_vencimento", "Escolha o dia do vencimento.")
        return dados


def primeira_matricula_form(dados, organizacao):
    """O formulário acima, ou None enquanto não há plano para escolher."""
    form = PrimeiraMatriculaForm(dados, organizacao=organizacao, prefix="matricula")
    return form if form.fields["plano"].queryset.exists() else None


class ImportarForm(forms.Form):
    lista = forms.CharField(
        label="Lista de alunos",
        widget=forms.Textarea(
            attrs={"rows": 10, "placeholder": "Ana Souza; (11) 99999-0000\nBruno Lima; 11988887777; bruno@email.com"}
        ),
        help_text="Um aluno por linha: nome, telefone de quem paga e e-mail (os dois últimos são opcionais). "
        "Pode copiar e colar da planilha, do bloco de notas ou do WhatsApp.",
    )

    def clean_lista(self):
        lista = self.cleaned_data["lista"]
        if sum(1 for linha in lista.splitlines() if linha.strip()) > importacao.MAX_LINHAS:
            raise forms.ValidationError(f"Cole no máximo {importacao.MAX_LINHAS} alunos de cada vez.")
        return lista


class PlanoForm(forms.ModelForm):
    valor = CampoReais(label="Valor mensal (R$)")

    class Meta:
        model = Plano
        fields = ["nome", "ativo"]
        labels = {"ativo": "Plano ativo"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sem_ativo_ao_criar(self)
        if self.instance.pk:
            self.fields["valor"].initial = em_reais(self.instance.valor_centavos)

    def save(self, commit=True):
        self.instance.valor_centavos = int(self.cleaned_data["valor"] * 100)
        return super().save(commit)


class DescontoEmReaisMixin(forms.ModelForm):
    """Desconto digitado em reais; guardado em centavos (como todo dinheiro do sistema)."""

    desconto = CampoReais(label="Desconto mensal (R$)", required=False, initial=0)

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


# Ano digitado errado (0026, 9999...) não pode virar matrícula nem quebrar o cálculo das cobranças
ANO_MINIMO, ANO_MAXIMO = 2000, 2100


def conferir_data(data):
    if data and not ANO_MINIMO <= data.year <= ANO_MAXIMO:
        raise forms.ValidationError(f"Confira o ano: use uma data entre {ANO_MINIMO} e {ANO_MAXIMO}.")
    return data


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

    def clean_inicio(self):
        return conferir_data(self.cleaned_data["inicio"])


class MatriculaEditarForm(DescontoEmReaisMixin):
    """Edição de matrícula: muda só as próximas cobranças, nunca as já geradas."""

    class Meta:
        model = Matricula
        fields = ["plano", "dia_vencimento", "desconto", "fim"]
        widgets = {"fim": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        labels = {**LABELS_MATRICULA, "fim": "Termina em"}
        help_texts = {"dia_vencimento": "De 1 a 28."}

    def __init__(self, *args, organizacao, **kwargs):
        super().__init__(*args, **kwargs)
        planos = Plano.objects.da(organizacao).filter(ativo=True)
        if self.instance.pk:
            # mantém na lista o plano atual, mesmo que tenha sido desativado
            planos = planos | Plano.objects.filter(pk=self.instance.plano_id)
        self.fields["plano"].queryset = planos.distinct()

    def clean_fim(self):
        fim = conferir_data(self.cleaned_data.get("fim"))
        if fim and fim < self.instance.inicio:
            raise forms.ValidationError("O fim não pode ser antes do início da matrícula.")
        return fim
