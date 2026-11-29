"""Configuración de Django para compras-ti-gobierno.

Base de datos:
- Por defecto PostgreSQL 16 + pgvector (variables POSTGRES_*).
- Modo de prueba rápido: ``DJANGO_DB_ENGINE=sqlite`` usa SQLite en memoria/archivo (las pruebas
  exclusivas de PostgreSQL —pgvector, pg_trgm— se omiten automáticamente).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-inseguro-cambiar")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Django solo procesa multipart en POST: el PUT de /api/rag/documentos/{id} reemplaza el archivo.
    "ninja.compatibility.files.fix_request_files_middleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DB_ENGINE = os.environ.get("DJANGO_DB_ENGINE", "postgresql").lower()

if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("SQLITE_PATH", str(BASE_DIR / "db.sqlite3")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "compras_ti"),
            "USER": os.environ.get("POSTGRES_USER", "compras_user"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "compras_pass"),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-gt"
TIME_ZONE = "America/Guatemala"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = REPO_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = REPO_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Integraciones ---
KAFKA_BOOTSTRAP_SERVERS = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC_EXPEDIENTES = os.environ.get("KAFKA_TOPIC_EXPEDIENTES", "expedientes.eventos")
MLFLOW_TRACKING_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
# Proveedor de LLM: "openrouter" (API key) o "claude-cli" (puente local scripts/claude_cli_proxy.py que usa la
# sesión autenticada de Claude Code del host; los contenedores lo alcanzan en host.docker.internal:8085).
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openrouter").strip().lower()
OPENAI_API_BASE = os.environ.get("OPENAI_API_BASE", "http://host.docker.internal:8085/v1")
CLAUDE_PROXY_TOKEN = os.environ.get("CLAUDE_PROXY_TOKEN", "")
LLM_TIMEOUT_SEGUNDOS = float(os.environ.get("LLM_TIMEOUT_SEGUNDOS", "300" if LLM_PROVIDER == "claude-cli" else "120"))
if LLM_PROVIDER == "claude-cli":
    MODELO_PRINCIPAL = os.environ.get("CLAUDE_MODELO_PRINCIPAL", "sonnet")  # orquestador, expertos, evaluador, revisor
    MODELO_AUDITOR = os.environ.get("CLAUDE_MODELO_AUDITOR", "opus")  # auditor anti-sesgo y validación cruzada
else:
    MODELO_PRINCIPAL = os.environ.get("MODELO_PRINCIPAL", "anthropic/claude-sonnet-5.5")
    MODELO_AUDITOR = os.environ.get("MODELO_AUDITOR", "openai/gpt-4o-mini")

# --- Orquestación multiagente (Fase 3) ---
# Tópico donde cada nodo del grafo publica su evento de avance.
KAFKA_TOPIC_AVANCE_AGENTES = os.environ.get("KAFKA_TOPIC_AVANCE_AGENTES", "eventos-compras-ti")
# URL del servidor MCP (streamable-http). Vacía ⇒ las herramientas se ejecutan en proceso.
MCP_URL = os.environ.get("MCP_URL", "")
MLFLOW_EXPERIMENTO_AGENTES = os.environ.get("MLFLOW_EXPERIMENTO_AGENTES", "compras-ti-agentes")
AGENTES_MLFLOW_HABILITADO = os.environ.get("AGENTES_MLFLOW_HABILITADO", "1") == "1"
AGENTES_KAFKA_HABILITADO = os.environ.get("AGENTES_KAFKA_HABILITADO", "1") == "1"
# El agent-worker lo activa: al recibir un expediente ejecuta el grafo de especificación.
AGENTES_AUTO_EJECUTAR = os.environ.get("AGENTES_AUTO_EJECUTAR", "0") == "1"

# --- API y gobernanza humana (Fase 4) ---
# Clave que el Director de TI presenta (cabecera X-Director-Token) para aprobar/firmar. Vacía ⇒ firma deshabilitada.
DIRECTOR_TOKEN = os.environ.get("DIRECTOR_TOKEN", "")
MAX_TAMANO_ARCHIVO_MB = int(os.environ.get("MAX_TAMANO_ARCHIVO_MB", "20"))

# --- RBAC y autenticación JWT (v2) ---
# Sin JWT_SECRET se deriva una clave de 256 bits del SECRET_KEY (HS256 exige ≥ 32 bytes, RFC 7518 §3.2).
JWT_SECRET = os.environ.get("JWT_SECRET", "") or hashlib.sha256(f"jwt:{SECRET_KEY}".encode()).hexdigest()
JWT_EXPIRACION_MINUTOS = int(os.environ.get("JWT_EXPIRACION_MINUTOS", "480"))
# Contraseña de los 5 usuarios de prueba sembrados (uno por rol). Sin variable: en DEBUG se usa la de
# desarrollo; en producción los usuarios quedan con contraseña inutilizable hasta que el admin la asigne.
USUARIOS_PRUEBA_PASSWORD = os.environ.get("USUARIOS_PRUEBA_PASSWORD", "")
USUARIOS_PRUEBA_PASSWORD_DEV = "Pruebas.ComprasTI.2026"
SSE_INTERVALO_SEGUNDOS = float(os.environ.get("SSE_INTERVALO_SEGUNDOS", "1.0"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    "loggers": {"kafka": {"level": "WARNING"}, "httpx": {"level": "WARNING"}, "mcp": {"level": "WARNING"}},
}
