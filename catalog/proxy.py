from django.conf import settings


def client_ip(request):
    peer = (request.META.get("REMOTE_ADDR") or "").strip()
    if peer in settings.CATALOG_TRUSTED_PROXIES:
        real = (request.META.get("HTTP_X_REAL_IP") or "").strip()
        if real:
            return real.split(",")[0].strip()
    # An empty REMOTE_ADDR (e.g. a unix socket) would crash django-ratelimit;
    # a shared bucket is better than a 500 on every login.
    return peer or "0.0.0.0"
