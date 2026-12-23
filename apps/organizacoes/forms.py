import uuid

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils.html import format_html

from . import chave_pix
from .models import TERMOS_VERSAO, AceiteTermos, Organizacao


class EntrarForm(AuthenticationForm):
    """Entra com o e-mail. O campo aceita texto livre: contas antigas e a demonstração
    entram pelo nome de usuário (ver seguranca.nome_de_login)."""

    username = forms.CharField(
        label="E-mail",
        widget=forms.TextInput(
            attrs={"autofocus": True, "autocomplete": "username", "inputmode": "email", "autocapitalize": "none"}
        ),
    )
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "E-mail ou senha incorretos. Confira e tente de novo.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs["maxlength"] = 254  # e-mail, não o nome de usuário


class CadastroForm(UserCreationForm):
    """Conta nova: só e-mail e senha. O nome de usuário (que o Django exige) é o próprio e-mail."""

    email = forms.EmailField(label="E-mail", required=True, widget=forms.EmailInput(attrs={"autofocus": True}))
    aceite = forms.BooleanField(
        required=True,
        error_messages={"required": "Para criar a conta, aceite os termos de uso e a política de privacidade."},
    )

    class Meta:
        model = User
        fields = ["email"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["aceite"].label = format_html(
            'Li e aceito os <a href="{}" target="_blank" class="underline">termos de uso</a> e a '
            '<a href="{}" target="_blank" class="underline">política de privacidade</a>',
            reverse("termos"),
            reverse("privacidade"),
        )

    def clean_email(self):
        email = self.cleaned_data["email"]
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Já existe uma conta com este e-mail. Entre com ele, ou crie uma senha nova em “Esqueci minha senha”."
            )
        return email

    def _nome_de_usuario(self):
        email = self.cleaned_data["email"].lower()
        if len(email) <= 150 and not User.objects.filter(username__iexact=email).exists():
            return email
        return "conta-" + uuid.uuid4().hex[:12]  # e-mail longo demais, ou igual a um nome antigo

    def save(self, commit=True):
        self.instance.username = self._nome_de_usuario()
        usuario = super().save(commit=commit)
        if commit:
            AceiteTermos.objects.create(usuario=usuario, versao=TERMOS_VERSAO)
        return usuario


class OnboardingForm(forms.Form):
    nome = forms.CharField(label="Nome do seu negócio", max_length=120)


class ChavePixForm(forms.ModelForm):
    class Meta:
        model = Organizacao
        fields = ["chave_pix"]
        labels = {"chave_pix": "Chave"}
        help_texts = {
            "chave_pix": "CPF, CNPJ, celular com DDD, e-mail ou chave aleatória. Quem recebe a cobrança vê a "
            "chave: se não quiser mostrar seu CPF, use uma aleatória."
        }
        widgets = {"chave_pix": forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "none"})}

    def clean_chave_pix(self):
        chave = " ".join(self.cleaned_data["chave_pix"].split())
        if chave:
            chave_pix.validar(chave)
        return chave
