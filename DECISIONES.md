# DECISIONES.md — Registro de decisiones técnicas

Decisiones de arquitectura y diseño tomadas durante la construcción del laboratorio (fases 1 a 5), con su
motivación y las alternativas descartadas. Formato breve tipo ADR.

## Infraestructura

### D-01 · Puertos del host configurables
- **Decisión**: todos los puertos publicados se parametrizan (`*_HOST_PORT` en `.env`).
- **Motivo**: en el equipo de desarrollo los puertos 8000 y 5000 ya estaban ocupados por otro proyecto; el
  `.env` local usa `BACKEND_HOST_PORT=8010` y `MLFLOW_HOST_PORT=5010`. Dentro de la red Docker los servicios
  siguen usando sus puertos estándar (`backend:8000`, `mlflow:5000`).

### D-02 · Docling opcional
- **Decisión**: `docling` se instala solo con `--build-arg INSTALL_DOCLING=true`; sin él, el extractor usa
  PyMuPDF / python-docx con la misma salida (Markdown + marcadores `<!-- pagina N -->`).
- **Motivo**: docling arrastra PyTorch (~2 GB) y descarga modelos; el fallback cubre los oficios y ofertas
  digitales. Verificado ambos caminos (Fase 2).

### D-03 · Embeddings deterministas de 384 dimensiones
- **Decisión**: *feature hashing* determinista en lugar de un modelo de embeddings descargado.
- **Motivo**: reproducibilidad en pruebas y cero dependencia de red; la dimensión (384) coincide con modelos
  tipo MiniLM para sustituirlo sin migrar la base. La búsqueda es híbrida (pgvector + `pg_trgm`).

### D-04 · Healthchecks en los 7 servicios
- **Decisión**: además de db/kafka/mlflow/backend, se añadieron healthchecks a `mcp-server` (socket),
  `agent-worker` (latido renovado en cada ciclo de *poll* de Kafka, margen de 15 min para grafos largos) y
  `frontend` (HTTP).
- **Motivo**: la auditoría e2e exige servicios *healthy*, no solo *running*.

## Gobernanza

### D-05 · Bitácora append-only encadenada por expediente
- `hash_actual = SHA-256(hash_previo + expediente_id + agente_rol + JSON canónico)`; génesis de 64 ceros.
  El modelo prohíbe editar/borrar y `verificar_integridad_expediente` también valida que los dictámenes
  sellados coincidan con la cadena. La API **bloquea la firma** si la cadena no es íntegra.

### D-06 · Clave de firma del Director (`DIRECTOR_TOKEN`)
- **Decisión**: `POST /revision-director` exige la cabecera `X-Director-Token` (comparación en tiempo constante).
  Sin `DIRECTOR_TOKEN` configurado la firma queda deshabilitada (HTTP 503).
- **Motivo**: sin autenticación cualquiera en la red podría firmar documentos oficiales. Es un control mínimo
  hasta integrar el SSO institucional (pendiente).

### D-07 · La decisión del Director se aplica por servicio compartido
- **Decisión**: `agentes.comun.aplicar_decision_director` la usan tanto el nodo `pausa_revision_humana`
  (reanudación del grafo con `interrupt`) como la API.
- **Motivo**: el *checkpointer* de LangGraph es en memoria dentro del agent-worker; la API web no puede
  reanudar ese hilo. El estado autoritativo es la base de datos + bitácora. Para reanudación persistente se
  recomienda `langgraph-checkpoint-postgres` (no incluido).

### D-08 · Escape de una oferta no invalida el expediente
- Un dictamen en Salida de Escape marca solo esa oferta (dictamen `PENDIENTE`), para no revertir la aprobación
  ya firmada de la especificación. El escape de una especificación sí pasa el expediente a `ESCAPE_HUMANO`.

## Agentes

### D-09 · Herramientas deterministas como fuente de verdad
- El código de insumo lo decide `buscar_codigo_insumo`; el LLM solo desempata **entre los candidatos** que la
  herramienta devuelve. La calificación de cada requisito la recalcula `verificar_regla_producto_superior`;
  si el LLM discrepa en el sentido del cumplimiento se activa la Salida de Escape.

### D-10 · Controles anti-alucinación del evaluador
1. La cita (`ofertado_por_proveedor`) debe constar en la página indicada (números exactos o ≥ 60 % de palabras).
2. La matriz debe cubrir exactamente los requisitos de la especificación aprobada.
3. Validación cruzada con el segundo modelo (otro proveedor) sobre la matriz final.

### D-11 · Ciclo de re-redacción ≤ 2
- El auditor anti-sesgo (herramienta + segundo LLM) puede devolver el borrador al experto como máximo 2 veces;
  si persisten hallazgos, Salida de Escape. Las observaciones del Director al "solicitar corrección" entran al
  experto por el mismo canal.

### D-12 · Fallos de Kafka/MLflow no detienen a los agentes
- La bitácora es el registro oficial; un fallo del bus o del servidor de trazas se registra en el log y el
  flujo continúa. La API informa `evento_publicado=false` si no pudo encolar el trabajo.

### D-13 · Modo `simulado` (sin API key)
- **Decisión**: `agentes/simulado.py` provee agentes deterministas que imitan errores típicos de un LLM (copian
  marcas del oficio en el primer borrador) para ejercitar los controles. Se usan en la evaluación y la
  auditoría e2e cuando no hay `OPENROUTER_API_KEY`, y quedan registrados como `simulado/...` en bitácora.
- **Límite**: no mide la calidad de un LLM real. El agent-worker **nunca** usa este modo automáticamente; solo
  se invoca de forma explícita (`manage.py ejecutar_flujo_agentes --llm simulado` o la suite de evaluación).

## Evaluación (Fase 5)

### D-14 · Definición de las métricas de éxito
- **Error de dictamen**: dictamen emitido distinto del esperado; los escalados a humano se reportan aparte (no
  son errores ni aciertos). Línea base del proceso manual: 2 de cada 10. Objetivo: ≤ 0.5 de cada 10.
- **Exactitud de insumos**: aciertos / casos (los escalados cuentan como no acertados).
- **Tiempo efectivo**: reloj de pared del grafo hasta la pausa para el Director (sin el tiempo humano).

### D-15 · Defectos descubiertos por la suite
- Evasión de marcas con separadores ("Forti Gate") y criterio invertido en "tiempo de respuesta de soporte".
  Ambos corregidos en `mcp_server/herramientas.py` con pruebas de regresión.

### D-16 · Integración real con OpenRouter: unidades y límites
- `ChatOpenRouter` recibe el *timeout* en **milisegundos** (SDK `timeout_ms`); se le pasaban segundos (120), cada
  intento expiraba a los 120 ms y el SDK reintentaba errores de conexión hasta 1 hora. Ahora se convierte y hay
  prueba de regresión.
- Sin `max_tokens`, OpenRouter reserva el máximo del modelo (65 536 tokens) por llamada y la rechaza si el saldo no lo
  cubre. Se fija `LLM_MAX_TOKENS=4096` (configurable en `.env`).
- `anthropic/claude-3.5-sonnet` ya no está disponible en OpenRouter: `MODELO_PRINCIPAL` por defecto pasa a
  `anthropic/claude-sonnet-5.5`; el auditor sigue siendo `openai/gpt-4o-mini` (otro proveedor, validación cruzada).

### D-17 · Pruebas reales de OpenRouter solo bajo demanda
- Consumen créditos: se omiten salvo `pytest -m openrouter`. Además, un escape causado por un **fallo técnico** del
  LLM (cuota, red, contrato inválido) ya no cuenta como éxito: la prueba exige que la bitácora registre el modelo
  real y tokens > 0. (Antes, dos pruebas "pasaban" porque el escape por fallo técnico era un resultado aceptado.)

### D-18 · Suite de 24 casos y solidez estadística
- 12 especificaciones (8 con marcas ocultas, 4 con códigos capciosos) y 12 ofertas (3 exactas, 3 superiores,
  4 incumplidas, 2 que deben activar la Salida de Escape).
- La métrica (a) se reporta con el límite superior exacto de Clopper-Pearson al 95 %. Con 12 dictámenes y 0 errores
  el límite es 2.2 de cada 10: **para demostrar ≤ 0.5 de cada 10 se necesitan ≥ 59 dictámenes sin error**. La suite
  confirma la tendencia, pero la afirmación estadística requiere ampliar con expedientes históricos.

### D-19 · Proveedor `claude-cli`: puente local a Claude Code
- **Decisión**: `scripts/claude_cli_proxy.py` (FastAPI + Uvicorn, `0.0.0.0:8085`) expone `/v1/chat/completions`
  compatible con OpenAI y ejecuta `claude -p --output-format json` por petición. `response_format=json_schema` se
  pasa a `--json-schema` (Claude Code valida la salida estructurada); los mensajes `system` van a `--system-prompt`
  (sustituye el prompt de Claude Code), sin herramientas (`--tools ""`), sin MCP, sin comandos y sin persistir
  sesión, en un directorio temporal para no cargar el CLAUDE.md del proyecto. Devuelve `usage` en formato OpenAI y
  el id real del modelo (`claude-sonnet-5-5`), que es lo que queda en la bitácora.
- **Seguridad**: el puerto debe ser visible para Docker, por lo que el puente exige `Authorization: Bearer
  CLAUDE_PROXY_TOKEN` (comparación en tiempo constante) y no arranca sin token; no registra el contenido de los
  prompts (ofertas confidenciales). Concurrencia acotada (2 procesos `claude` simultáneos).
- **Modelos**: `sonnet` para orquestador/expertos/evaluador/revisor y `opus` para el auditor anti-sesgo y la
  validación cruzada. La validación cruzada pasa a ser entre dos modelos de la misma familia (Claude) en lugar de
  dos proveedores: es menos independiente que Claude + OpenAI; con OpenRouter se puede volver a un auditor de otro proveedor.
- **Alcance**: usa la suscripción personal del desarrollador; adecuado para desarrollo, evaluación y demostración
  locales. Un despliegue institucional debe usar API keys con condiciones comerciales.
- `--bare` no sirve: omite el inicio de sesión de la suscripción (exige API key).

### D-20 · La garantía de la especificación se evalúa en el dictamen
- Defecto hallado por la prueba real con Claude: la garantía vive en un campo propio de la especificación y el
  evaluador solo revisaba `caracteristicas`; el Revisor Final (Proxy DTI) lo detectó y escaló. Ahora
  `requisitos_evaluables()` añade la garantía como requisito verificable con cita de página.

### D-21 · Defectos de las herramientas deterministas hallados por los LLM reales
La evaluación con Claude (sonnet + opus) produjo escalamientos que, al revisarlos, eran defectos de las
herramientas y no del modelo:
- `verificar_regla_producto_superior` redactaba "inferior al **mínimo** '8 horas'" para un requisito de **máximo**;
  el auditor (opus) lo señaló como inconsistencia y escaló un dictamen correcto. Ahora nombra "máximo permitido" o
  "mínimo exigido" según el criterio.
- `auditar_sesgo_y_marcas` marcaba los SLA de servicio en horas ("atención y reparación en 8 horas") como plazos de
  entrega irrealizables, lo que agotaba los ciclos de re-redacción. Ahora distingue SLA de plazo de entrega de bienes.
- Los datos de prueba de la propia suite tenían defectos que los modelos señalaron con razón (unidad requirente
  distinta a la del oficio, una página faltante en las ofertas, oficios sin plazo de entrega); se corrigieron.

### D-22 · Escalamientos de especificaciones con LLM reales
Con modelos reales, una parte de las especificaciones termina en Salida de Escape porque el auditor (opus) exige
datos que el oficio no trae (p. ej. presupuesto PoE, si las horas son hábiles o calendario, lugar del servicio).
Es el comportamiento deseado por la regla "cero alucinaciones": el sistema pide el dato al humano en lugar de
inventarlo. La tasa de resolución automática se reporta como métrica aparte en `metricas_exito.md`.

## Pendientes conocidos
- **Saldo en OpenRouter**: la cuenta tiene `total_credits = 0` (el tope de USD 100 de la key es un límite de gasto, no
  saldo). Con créditos: `pytest -m openrouter`, `evaluar_calidad_mlflow.py --llm openrouter` y
  `auditoria_e2e.py --llm openrouter`.
- Validar códigos de insumo y renglones contra el Catálogo de Insumos de Guatecompras y el Manual del MINFIN.
- Autenticación institucional (SSO) en lugar de la clave compartida del Director.
- Checkpointer persistente de LangGraph si se requiere reanudar el mismo hilo tras reinicios.
