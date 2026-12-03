from django.shortcuts import redirect
from django.contrib import messages
from django.contrib.auth import logout

from accounts.models import DistrictAccount


class DistrictForcePasswordChangeMiddleware:
    """
    Enforces mandatory password replacement on first login (or after admin reset)
    for District User accounts before they can access any workspace endpoint.
    """
    EXEMPT_PREFIXES = (
        '/accounts/change-password/',
        '/accounts/logout/',
        '/static/',
        '/media/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and user.is_authenticated and not user.is_superuser:
            path = request.path or ''
            if not any(path.startswith(prefix) for prefix in self.EXEMPT_PREFIXES):
                dist_accounts = DistrictAccount.objects.filter(user=user)
                if dist_accounts.exists():
                    active_accounts = dist_accounts.filter(is_active=True, is_archived=False)
                    if not active_accounts.exists() and not user.scoped_roles.exclude(role='DISTRICT_USER').exists():
                        logout(request)
                        messages.error(
                            request,
                            "Your District User account has been deactivated. Please contact the System Administrator."
                        )
                        return redirect('login')

                    if active_accounts.filter(must_change_password=True).exists():
                        return redirect('district_change_password')

        return self.get_response(request)
