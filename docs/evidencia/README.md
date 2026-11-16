# Evidencia de ejecución

Salidas de pruebas y verificaciones de cada fase, generadas por los scripts del repositorio.

| Archivo | Contenido |
|---|---|
| `fase1_pytest.txt` | Ejecución de `pytest` de la Fase 1 contra PostgreSQL 16 + pgvector |
| `fase1_servicios.txt` | `docker compose ps` y respuesta de `GET /api/health` |
| `fase2_pytest.txt` | Ejecución de `pytest` de la Fase 2 (extractor, exportador, herramientas MCP) |
| `fase2_docling_y_mcp_http.txt` | Extracción con docling (imagen opcional) y llamadas reales al servidor MCP por HTTP |
| `fase3_pytest.txt` | Suite completa con `tests/test_flujo_multiagente.py` (modo mock; las pruebas reales de OpenRouter se omiten sin API key) |
| `fase3_demo_e2e.txt` | Grafos ejecutados contra el stack real: herramientas por MCP HTTP, eventos en Kafka `eventos-compras-ti` y corridas/trazas en MLflow |
