from ipaddress import ip_address

from django.contrib.auth import logout
from django.core.exceptions import SuspiciousOperation
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin


class TrustedRealIPMiddleware(MiddlewareMixin):
    """Enabled only when ingress overwrites X-Real-IP with the client address."""

    def process_request(self, request):
        address = request.headers.get("X-Real-IP")
        if address:
            try:
                request.META["REMOTE_ADDR"] = str(ip_address(address))
            except ValueError as error:
                raise SuspiciousOperation("Invalid forwarded client address") from error


class ActiveAccountMiddleware(MiddlewareMixin):
    """Respect profile suspension for sessions issued before an admin change."""

    def process_request(self, request):
        if request.user.is_authenticated:
            profile = getattr(request.user, "profile", None)
            if profile and not profile.is_account_active:
                logout(request)

    def process_response(self, request, response):
        if request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
