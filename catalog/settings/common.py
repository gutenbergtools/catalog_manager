import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

LOG_DIR = BASE_DIR / "logs"
try:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
except OSError:  # read-only install: fall back to console logging
    LOG_DIR = None
_DEFAULT_KEY = "insecure-development-key-do-not-use-in-production"
SECRET_KEY = _DEFAULT_KEY
DEBUG = False
# The refuse-to-boot check for the default key lives in wsgi.py: it can only
# run after the full settings (including local_settings) have loaded.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = []
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "catalog.apps.CatalogConfig",
    "procrastinate.contrib.django",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Kept high in the stack so its process_response also runs for responses
    # converted from exceptions (403/500), which inner middleware never see.
    "catalog.middleware.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "catalog.urls"
WSGI_APPLICATION = "catalog.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "catalog" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "catalog.middleware.brand",
            ]
        },
    }
]
DATABASES = {
    "default": {
        # Auth/session/admin tables live in the same Postgres server as the
        # book data, but in their own schema (default: "django"), so the two
        # never mix. The schema is created automatically on first connect.
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "gutenberg",
        "USER": "gutenberg",
        "PASSWORD": "",
        "HOST": "127.0.0.1",
        "PORT": "5432",
        "OPTIONS": {"options": "-csearch_path=django"},
    },
}
AUTH_SCHEMA = "django"


def _sync_pg_env():
    """Mirror DATABASES into the PG* variables libgutenberg reads."""
    db = DATABASES["default"]
    for env_key, db_key in (
        ("PGHOST", "HOST"),
        ("PGPORT", "PORT"),
        ("PGDATABASE", "NAME"),
        ("PGUSER", "USER"),
        ("PGPASSWORD", "PASSWORD"),
    ):
        value = db.get(db_key)
        if value not in (None, ""):
            os.environ[env_key] = str(value)


_sync_pg_env()
MIGRATION_MODULES = {"catalog": None}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": str(BASE_DIR / "cache"),
        "OPTIONS": {"MAX_ENTRIES": 100000},
    }
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        **(
            {
                "file": {
                    "class": "logging.handlers.RotatingFileHandler",
                    "filename": str(LOG_DIR / "catalog_manager.log"),
                    "maxBytes": 5000000,
                    "backupCount": 5,
                    "formatter": "plain",
                    "encoding": "utf-8",
                }
            }
            if LOG_DIR is not None
            else {}
        ),
    },
    "root": {"handlers": ["console"] + (["file"] if LOG_DIR is not None else []), "level": "INFO"},
    # Procrastinate logs every job's kwargs at INFO; job payloads carry
    # metadata and email addresses, so keep them out of the logs.
    "loggers": {"procrastinate": {"level": "WARNING"}},
}
# A stuck mail relay must not hang a request or worker.
EMAIL_TIMEOUT = 30
DEFAULT_FROM_EMAIL = "catalog@localhost"
# Password-set links live for this many seconds; two hours, not Django's
# three-day default, because resending from the user admin is one click.
PASSWORD_RESET_TIMEOUT = 7200

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "books"
LOGOUT_REDIRECT_URL = "login"
ADMIN_URL = "admin"
SESSION_COOKIE_NAME = "catalog_cat"
CSRF_COOKIE_NAME = "catalog_cat_csrf"
CSRF_COOKIE_HTTPONLY = True
DATA_UPLOAD_MAX_MEMORY_SIZE = 1048576
SESSION_COOKIE_AGE = 43200
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
# SESSION_COOKIE_SECURE, CSRF_COOKIE_SECURE and SECURE_HSTS_SECONDS are set in
# settings/__init__.py once the effective DEBUG is known.
# Behind the proxy, links and emails must carry the public host, not the
# local socket Django listens on.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
# The redirect stays opt-in: behind a TLS-terminating proxy that does not
# pass X-Forwarded-Proto it loops, so the proxy should send http -> https.
SECURE_SSL_REDIRECT = False
PAGE_SIZE = 50
RATE_LOGIN = "10/m"
RATE_LOGIN_USER = "10/m"
RATE_POST = "60/m"
CATALOG_TRUSTED_PROXIES = ["127.0.0.1", "::1"]
# Callable path: django-ratelimit resolves X-Real-IP only from trusted proxies.
RATELIMIT_IP_META_KEY = "catalog.proxy.client_ip"
# Who may use the site: membership in this Django auth group (see
# catalog/apps.py, which creates it on migrate).
CATALOGUER_GROUP = "cataloguer"
# --- Job queue (API) -------------------------------------------------------
# A producer adds a job over HTTPS. Procrastinate stores it in Postgres (it is
# the "procrastinate.contrib.django" app above). A worker on the PGLAF system
# connects to the same database and runs gitpull there. The Django app never
# runs gitpull.
JOBQUEUE_API_TOKEN = ""
