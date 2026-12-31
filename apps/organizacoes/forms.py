import uuid

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm
from django.contrib.auth.models import User
from django.db import IntegrityError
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


# As regras de AUTH_PASSWORD_VALIDATORS numa frase; o detalhe aparece só se a senha for recusada
AJUDA_SENHA = "8 caracteres ou mais, misturando letras e números."


class CadastroForm(forms.ModelForm):
    """Conta nova: só e-mail e senha. O nome de usuário (que o Django exige) é o próprio e-mail.

    A senha é pedida uma vez: dá para conferir em "Mostrar" (static/js/app.js) e, se errar
    mesmo assim, há o "Esqueci minha senha"."""

    email = forms.EmailField(
        label="E-mail", widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email"})
    )
    password1 = forms.CharField(
        label="Senha",
        strip=False,
        help_text=AJUDA_SENHA,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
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

    @staticmethod
    def _em_uso(email):
        return User.objects.filter(email__iexact=email).exists()

    def clean_email(self):
        email = self.cleaned_data["email"]
        if self._em_uso(email):
            raise forms.ValidationError(
                "Já existe uma conta com este e-mail. Entre com ele, ou crie uma senha nova em “Esqueci minha senha”."
            )
        return email

    def _post_clean(self):
        # Aqui, e não no clean: a comparação com o e-mail precisa da instância preenchida
        super()._post_clean()
        senha = self.cleaned_data.get("password1")
        if senha:
            try:
                password_validation.validate_password(senha, self.instance)
            except forms.ValidationError as e:
                self.add_error("password1", e)

    def _nome_de_usuario(self):
        email = self.cleaned_data["email"].lower()
        if len(email) <= 150 and not User.objects.filter(username__iexact=email).exists():
            return email
        return "conta-" + uuid.uuid4().hex[:12]  # e-mail longo demais, ou igual a um nome antigo

    def save(self, commit=True):
        """IntegrityError se outro pedido criar uma conta com o mesmo e-mail neste meio-tempo."""
        self.instance.username = self._nome_de_usuario()
        # Depois de escolher o nome: se a outra conta já existia, aparece aqui; se surgir
        # daqui em diante, o nome de usuário, que é o e-mail, não deixa gravar a segunda
        if self._em_uso(self.instance.email):
            raise IntegrityError("e-mail em uso")
        self.instance.set_password(self.cleaned_data["password1"])
        usuario = super().save(commit=commit)
        if commit:
            AceiteTermos.objects.create(usuario=usuario, versao=TERMOS_VERSAO)
        return usuario


class EsqueciSenhaForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].label = "E-mail"  # como no resto do sistema (o Django traz "Email")


class NovaSenhaForm(SetPasswordForm):
    """Senha nova, pelo link do e-mail."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].help_text = AJUDA_SENHA
        self.fields["new_password2"].label = "Repita a senha nova"
        self.fields["new_password2"].help_text = ""


class AlterarSenhaForm(NovaSenhaForm, PasswordChangeForm):
    """Senha nova, em Configurações: pede também a atual."""

    field_order = ["old_password", "new_password1", "new_password2"]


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
