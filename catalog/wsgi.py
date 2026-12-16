import os

from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "catalog.settings")
application = get_wsgi_application()

from django.conf import settings  # noqa: E402

from .settings.common import _DEFAULT_KEY  # noqa: E402

# Placeholders people copy from the docs or the example settings.
_PLACEHOLDER_KEYS = {
    _DEFAULT_KEY,
    "replace-this-with-50-random-characters",
    "changeme",
    "secret",
}

# Runs at server boot, after local_settings has had its say.
if not settings.DEBUG and (settings.SECRET_KEY in _PLACEHOLDER_KEYS or len(settings.SECRET_KEY) < 50):
    raise ImproperlyConfigured("Set a long, random SECRET_KEY (50+ characters) when DEBUG=0.")
