from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils.html import format_html

from .models import TERMOS_VERSAO, AceiteTermos


class CadastroForm(UserCreationForm):
    email = forms.EmailField(label="E-mail", required=True)
    aceite = forms.BooleanField(
        required=True,
        error_messages={"required": "Para criar a conta, aceite os termos de uso e a política de privacidade."},
    )

    class Meta:
        model = User
        fields = ["username", "email"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["aceite"].label = format_html(
            'Li e aceito os <a href="{}" target="_blank" class="underline">termos de uso</a> e a '
            '<a href="{}" target="_blank" class="underline">política de privacidade</a>',
            reverse("termos"),
            reverse("privacidade"),
        )

    def save(self, commit=True):
        usuario = super().save(commit=commit)
        if commit:
            AceiteTermos.objects.create(usuario=usuario, versao=TERMOS_VERSAO)
        return usuario


class OnboardingForm(forms.Form):
    nome = forms.CharField(label="Nome do seu negócio", max_length=120)
