# Evidencia de ejecución

Salidas de pruebas y verificaciones de cada fase, generadas por los scripts del repositorio.

| Archivo | Contenido |
|---|---|
| `fase1_pytest.txt` | Ejecución de `pytest` de la Fase 1 contra PostgreSQL 16 + pgvector |
| `fase1_servicios.txt` | `docker compose ps` y respuesta de `GET /api/health` |
| `fase2_pytest.txt` | Ejecución de `pytest` de la Fase 2 (extractor, exportador, herramientas MCP) |
| `fase2_docling_y_mcp_http.txt` | Extracción con docling (imagen opcional) y llamadas reales al servidor MCP por HTTP |
| `fase3_pytest.txt` | Suite completa con `tests/test_flujo_multiagente.py` (modo mock; las pruebas reales de OpenRouter se omiten sin API key) |
| `fase4_pytest.txt` | Suite completa incluida `tests/test_api_endpoints.py` (integración de la API Ninja) |
| `fase4_frontend_build.txt` | `tsc --noEmit && vite build` sin errores |
| `fase4_verificacion_en_vivo.txt` | Recorrido por el proxy del frontend: carga de PDF → Kafka → agentes → SSE → firma → descarga `.docx` |
| `metricas_exito.md` | Reporte comparativo de las 3 métricas de éxito (24 casos) generado por `scripts/evaluar_calidad_mlflow.py` |
| `evaluacion_casos.json` · `evaluacion_salida.txt` | Datos por caso y salida de consola de la misma corrida (también en MLflow) |
| `auditoria_e2e.txt` | Autoinspección del stack: 7 servicios healthy, ambos flujos e2e, Kafka y MLflow |
| `fase5_pytest.txt` | Suite completa de pytest al cierre de la Fase 5 |
| `fase3_demo_e2e.txt` | Grafos ejecutados contra el stack real: herramientas por MCP HTTP, eventos en Kafka `eventos-compras-ti` y corridas/trazas en MLflow |
| `openrouter_pytest.txt` | `pytest -m openrouter` con la key real: rechazado por OpenRouter por saldo insuficiente (`total_credits = 0`) |
