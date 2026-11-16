import pytest
from django.core.management import call_command
from django.db import connection


def pytest_collection_modifyitems(config, items):
    from django.conf import settings

    # Las pruebas reales contra OpenRouter consumen créditos: solo corren si se piden con `-m openrouter`.
    if "openrouter" not in (config.getoption("-m") or ""):
        omitir_real = pytest.mark.skip(reason="prueba real de OpenRouter: ejecutar con -m openrouter")
        for item in items:
            if "openrouter" in item.keywords:
                item.add_marker(omitir_real)

    if settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
        omitir = pytest.mark.skip(reason="requiere PostgreSQL (modo rápido SQLite activo)")
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(omitir)


@pytest.fixture
def semilla(db):
    call_command("seed_datos_ti", verbosity=0)


@pytest.fixture
def es_postgres(db):
    return connection.vendor == "postgresql"
