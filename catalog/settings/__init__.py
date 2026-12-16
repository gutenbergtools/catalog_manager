from .common import *
from .common import DEBUG, _sync_pg_env

try:
    from .local_settings import *
except ModuleNotFoundError as exc:
    # Only a missing local_settings module is optional: a failure inside it
    # (a typo, a missing package) must not silently fall back to defaults.
    if exc.name != f"{__name__}.local_settings":
        raise

# Derived from the effective DEBUG, after local_settings had its say: a
# development machine that sets DEBUG=True must not keep secure-only cookies.
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000

# libgutenberg reads PG* from the environment, so re-sync after local_settings
# has had a chance to override DATABASES.
_sync_pg_env()
