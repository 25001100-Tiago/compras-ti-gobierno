import pytest
from django.core.management import call_command
from django.db import connection


def pytest_collection_modifyitems(config, items):
    from django.conf import settings

    # Las pruebas con LLM real (claude-cli u OpenRouter) consumen cuota: solo corren con `-m llm_real`.
    if "llm_real" not in (config.getoption("-m") or ""):
        omitir_real = pytest.mark.skip(reason="prueba con LLM real: ejecutar con -m llm_real")
        for item in items:
            if "llm_real" in item.keywords:
                item.add_marker(omitir_real)

    if settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
        omitir = pytest.mark.skip(reason="requiere PostgreSQL (modo rápido SQLite activo)")
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(omitir)


@pytest.fixture
def semilla(db):
    call_command("seed_datos_ti", verbosity=0)


# --------------------------------------------------------------------------- RBAC (v2)
# Los 5 usuarios de prueba (username = código de rol) los siembra la migración 0005. pytest-django ejecuta con
# DEBUG=False, por lo que la migración los deja con contraseña inutilizable (comportamiento de producción);
# aquí se les asigna una contraseña conocida una vez creada la base de pruebas.
PASSWORD_PRUEBAS = "Pruebas.ComprasTI.2026"
ROLES_PRUEBA = ("admin", "analista_ti", "directordti", "auditor", "solicitante")


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    from django.contrib.auth.hashers import make_password

    from core.models import Usuario

    with django_db_blocker.unblock():
        Usuario.objects.filter(username__in=ROLES_PRUEBA).update(password=make_password(PASSWORD_PRUEBAS))


def token_de(username: str) -> str:
    from core.models import Usuario
    from core.rbac import emitir_token

    return emitir_token(Usuario.objects.select_related("rol").get(username=username))["access_token"]


def auth_de(username: str) -> dict[str, str]:
    """Cabecera ``Authorization`` (kwargs del test client) del usuario de prueba indicado."""
    return {"HTTP_AUTHORIZATION": f"Bearer {token_de(username)}"}


@pytest.fixture(autouse=True)
def _hash_rapido(settings):
    # Acelera altas/cambios de contraseña en pruebas; PBKDF2 sigue disponible para los usuarios sembrados.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher",
                                 "django.contrib.auth.hashers.PBKDF2PasswordHasher"]


@pytest.fixture
def client(db):
    """Cliente de pruebas autenticado como el usuario de prueba ``analista_ti`` (crea y procesa expedientes).

    Cada petición puede sustituir la identidad pasando ``**auth_de("<rol>")``.
    """
    from django.test import Client

    return Client(**auth_de("analista_ti"))


@pytest.fixture
def anonimo():
    from django.test import Client

    return Client()


@pytest.fixture
def es_postgres(db):
    return connection.vendor == "postgresql"
