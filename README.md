# compras-ti-gobierno

Sistema multiagente para redactar **Especificaciones Técnicas** sin marcas y emitir **Dictámenes
Técnicos** binarios ("SÍ CUMPLE" / "NO CUMPLE") en un Departamento de TI Gubernamental de Guatemala,
con trazabilidad SHA-256 encadenada y firma obligatoria del Director de TI. Ver `CLAUDE.md`.

## Inicio rápido

```bash
cp .env.example .env            # ajustar OPENROUTER_API_KEY y, si hay conflicto, *_HOST_PORT
docker compose up -d --build
docker compose exec backend python backend/manage.py seed_datos_ti
curl http://localhost:${BACKEND_HOST_PORT:-8000}/api/health
```

| Servicio | URL (host) |
|---|---|
| API / docs OpenAPI | `http://localhost:8000/api/docs` |
| Admin de auditoría | `http://localhost:8000/admin/` |
| MLflow | `http://localhost:5000` |
| Frontend | `http://localhost:5173` |
| MCP (streamable-http) | `http://localhost:8765/mcp` |
| Kafka (desde el host) | `localhost:29092` |

## Pruebas

```bash
./scripts/run_tests.sh                 # PostgreSQL real dentro de Docker (suite completa)
DJANGO_DB_ENGINE=sqlite pytest         # modo rápido sin Docker (omite pruebas exclusivas de PostgreSQL)
```

> Los códigos de insumo y renglones de la semilla son ilustrativos; validarlos contra el Catálogo de
> Insumos de Guatecompras y el Manual de Clasificaciones Presupuestarias antes de un uso real.
