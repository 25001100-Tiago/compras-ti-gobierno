import pytest
from django.core.management import call_command
from django.db import connection


def pytest_collection_modifyitems(config, items):
    from django.conf import settings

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
