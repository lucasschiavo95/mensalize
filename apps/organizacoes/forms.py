from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User


class CadastroForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email"]


class OnboardingForm(forms.Form):
    nome = forms.CharField(label="Nome do seu negócio", max_length=120)
