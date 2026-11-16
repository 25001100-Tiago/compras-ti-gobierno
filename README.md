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

## Flujo multiagente (Fase 3)

Dos grafos LangGraph (`backend/agentes/`) con 9 roles: Orquestador, 4 Expertos de dominio, Gestor de
insumos, Auditor anti-sesgo (segundo LLM + `auditar_sesgo_y_marcas`, máx. 2 ciclos de re-redacción),
Evaluador de ofertas y Revisor final (Proxy DTI). Cada nodo publica su avance en Kafka
(`eventos-compras-ti`), escribe en la bitácora SHA-256 y queda trazado en MLflow (`compras-ti-agentes`).
El flujo se pausa (`interrupt`) en `PENDIENTE_REVISION_HUMANA` hasta la decisión del Director.

```bash
# El agent-worker ejecuta el grafo al recibir eventos (requiere OPENROUTER_API_KEY en .env):
#   {"tipo": "GENERAR_ESPECIFICACION", "expediente_id": N}   {"tipo": "EVALUAR_OFERTA", "oferta_id": N}
# Demo end-to-end (LLM simulado si no hay API key):
docker compose run --rm -e MCP_URL=http://mcp-server:8765/mcp backend python scripts/demo_flujo_multiagente.py
```

## API y frontend ejecutivo (Fase 4)

| Método y ruta | Uso |
|---|---|
| `POST /api/expedientes` | Oficio (PDF/DOCX/TXT o texto) → evento Kafka del flujo de Especificación |
| `POST /api/ofertas` | Oferta sobre especificación firmada → evento Kafka del flujo de Dictamen |
| `GET /api/expedientes[?bandeja=true]`, `GET /api/expedientes/{id}` | Consulta; `bandeja` = pendientes del Director |
| `GET /api/expedientes/{id}/bitacora` | Pasos con hashes SHA-256 e integridad de la cadena |
| `GET /api/expedientes/{id}/stream` | Server-Sent Events (`paso`, `estado`, `fin`; reconexión con `Last-Event-ID`) |
| `POST /api/expedientes/{id}/revision-director` | `aprobar_y_firmar` / `solicitar_correccion` (cabecera `X-Director-Token` = `DIRECTOR_TOKEN` de `.env`) |
| `GET /api/expedientes/{id}/especificacion.docx`, `GET /api/ofertas/{id}/dictamen.docx` | Word oficial (solo firmado) |

El frontend (`http://localhost:5173`) tiene tres pantallas: **Nuevo Proceso**, **Monitor Multiagente en Vivo**
y **Bandeja de Revisión y Firma del Director de TI**.

## Pruebas

```bash
./scripts/run_tests.sh                 # PostgreSQL real dentro de Docker (suite completa)
DJANGO_DB_ENGINE=sqlite pytest         # modo rápido sin Docker (omite pruebas exclusivas de PostgreSQL)
./scripts/run_tests.sh -m openrouter   # pruebas reales contra OpenRouter (se omiten sin API key)
```

> Los códigos de insumo y renglones de la semilla son ilustrativos; validarlos contra el Catálogo de
> Insumos de Guatecompras y el Manual de Clasificaciones Presupuestarias antes de un uso real.
