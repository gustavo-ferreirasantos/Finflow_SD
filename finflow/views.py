from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.views.csrf import csrf_failure as default_csrf_failure


def csrf_failure(request, reason="", **kwargs):
    path = request.path
    if path == "/accounts/logout/" and request.method == "POST":
        logout(request)
        return redirect(settings.LOGOUT_REDIRECT_URL)
    if path in ("/accounts/login/", "/admin/login/") and request.method == "POST":
        messages.warning(request, "Sua sessão expirou. Tente entrar novamente.")
        return redirect(request.get_full_path())
    return default_csrf_failure(request, reason=reason, **kwargs)