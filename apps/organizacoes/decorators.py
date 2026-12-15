from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


def requer_organizacao(view):
    """Exige login e uma organização; sem ela, manda para o onboarding."""

    @login_required
    @wraps(view)
    def _view(request, *args, **kwargs):
        if request.organizacao is None:
            return redirect("onboarding")
        return view(request, *args, **kwargs)

    return _view
