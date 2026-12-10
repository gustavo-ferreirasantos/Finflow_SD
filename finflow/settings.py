"""
Django settings for finflow project (projetosd_docker_2026 / Cloud ready).

Variáveis de ambiente lidas (vêm de .env -> docker-compose.yml -> container web):
  IS_PRODUCTION, DEBUG, DOMAIN_NAME, PG_APP_USER, PG_APP_PASSWORD_FILE,
  SECRET_KEY_FILE, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD_FILE, DEFAULT_FROM_EMAIL
Opcionais: ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, PG_HOST, PG_DB, USE_SQLITE, EMAIL_HOST,
EMAIL_PORT, EMAIL_TIMEOUT, SITE_BASE_URL
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default="0"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "t", "yes", "y")


def env_list(name, default=""):
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def read_secret(env_var, default=""):
    """Lê um Docker secret (arquivo em /run/secrets/...) apontado por uma variável *_FILE."""
    path = os.environ.get(env_var)
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return default


IS_PRODUCTION = env_bool("IS_PRODUCTION", "0")
# Em produção o DEBUG é sempre desligado, mesmo que o .env diga o contrário.
DEBUG = env_bool("DEBUG", "1") and not IS_PRODUCTION

SECRET_KEY = read_secret(
    "SECRET_KEY_FILE",
    "django-insecure-449p6n6y3_f-orcl!s6*+wtidi4m3k&lq5%j%+*s0o7@@f6c^(",
)

# --- Hosts / HTTPS atrás do proxy Nginx --------------------------------------
# DOMAIN_NAME vem do .env (projetosd.local em dev, finflow.online em produção)
DOMAIN_NAME = os.getenv("DOMAIN_NAME", "projetosd.local")
ALLOWED_HOSTS = env_list(
    "ALLOWED_HOSTS",
    f"{DOMAIN_NAME},www.{DOMAIN_NAME},api.{DOMAIN_NAME},status.{DOMAIN_NAME},localhost,127.0.0.1,web",
)
CSRF_TRUSTED_ORIGINS = env_list(
    "CSRF_TRUSTED_ORIGINS",
    f"https://{DOMAIN_NAME},https://www.{DOMAIN_NAME}",
)
# O Nginx termina o TLS e repassa X-Forwarded-Proto / X-Forwarded-Host
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

if IS_PRODUCTION:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # O redirecionamento 80 -> 443 já é feito pelo Nginx.
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0"))


# --- Application definition ---------------------------------------------------
INSTALLED_APPS = [
    'jazzmin',                      # Interface aprimorada para o dashboard de admin

    'django.contrib.admin',         # O site de administração
    'django.contrib.auth',          # Um sistema de autenticação
    'django.contrib.contenttypes',  # Um framework para tipos de conteúdo
    'django.contrib.sessions',      # Um framework de sessão
    'django.contrib.messages',      # Um framework de envio de mensagem
    'django.contrib.staticfiles',   # Um framework para gerenciamento de arquivos estático

    'django.contrib.humanize',      # Humanização de números/datas
    'users',
    'finances',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',   # estáticos servidos pelo próprio Gunicorn
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'finflow.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'users.context_processors.active_workspace_processor',
            ],
        },
    },
]

WSGI_APPLICATION = 'finflow.wsgi.application'


# --- Database -----------------------------------------------------------------
# Docker/Cloud: PostgreSQL (container projetosd_db). USE_SQLITE=1 mantém o modo local antigo.

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.getenv("PG_DB", "projetosd"),
        'USER': os.getenv("PG_APP_USER", "projetosd"),
        'PASSWORD': read_secret("PG_APP_PASSWORD_FILE", os.getenv("PG_APP_PASSWORD", "")),
        'HOST': os.getenv("PG_HOST", "projetosd_db"),
        'PORT': os.getenv("PG_PORT", "5432"),
        'CONN_MAX_AGE': 60,
    }
}


# --- Password validation --------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# --- Internationalization ---------------------------------------------------------
LANGUAGE_CODE = 'pt-br'
TIME_ZONE = 'America/Sao_Paulo'
USE_I18N = True
USE_TZ = True


# --- Static files -----------------------------------------------------------------
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
WHITENOISE_USE_FINDERS = DEBUG
WHITENOISE_MANIFEST_STRICT = False
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if IS_PRODUCTION
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# --- Cache ---------------------------------------------------------------------
# Usado pelas cotações (finances/services.py). Cache em arquivo porque o gunicorn
# roda com 2 workers e os dois enxergam o mesmo diretório; não precisa de tabela no banco.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": os.getenv("CACHE_DIR", "/tmp/finflow_cache"),
    }
}


# --- Autenticação -------------------------------------------------------------------
LOGIN_REDIRECT_URL = 'finances:dashboard'
LOGOUT_REDIRECT_URL = 'login'
LOGIN_URL = 'login'


# E-mail (recuperação de senha, convites, alertas de orçamento)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = read_secret("EMAIL_HOST_PASSWORD_FILE", os.getenv("EMAIL_HOST_PASSWORD", ""))
# SMTP real assim que EMAIL_HOST_USER + a secret email_pass estiverem preenchidos (dev ou prod).
# Sem credenciais, os e-mails vão para o console (docker compose logs -f web).
if EMAIL_HOST_USER and EMAIL_HOST_PASSWORD:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
    EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = True
    # Evita prender um worker do gunicorn se o servidor SMTP não responder
    EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT") or "10")
    DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL") or EMAIL_HOST_USER
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
    DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL") or f"finflow@{DOMAIN_NAME}"

# Remetente com nome ("FinFlow <...>") para o destinatário reconhecer o remetente
if "<" not in DEFAULT_FROM_EMAIL:
    DEFAULT_FROM_EMAIL = f"FinFlow <{DEFAULT_FROM_EMAIL}>"

# URL canônica dos links nos e-mails (independe do host usado na requisição,
# evitando links como http://localhost/... em mensagens reais)
SITE_BASE_URL = (
    os.getenv("SITE_BASE_URL")
    or (f"https://{DOMAIN_NAME}" if IS_PRODUCTION else "http://localhost:8080")
).rstrip("/")


# --- Logging ------------------------------------------------------------------
# Garante que falhas de envio de e-mail (convites, alertas) apareçam em
# "docker compose logs web", inclusive em produção. O DEFAULT_LOGGING do Django
# é aplicado antes deste bloco (disable_existing_loggers=False), então apenas
# acrescentamos um handler para os loggers da aplicação.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "app": {"format": "[{levelname}] {asctime} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "app_console": {"class": "logging.StreamHandler", "formatter": "app"},
    },
    "loggers": {
        "users.views": {"handlers": ["app_console"], "level": "INFO"},
        "finances.views": {"handlers": ["app_console"], "level": "INFO"},
    },
}