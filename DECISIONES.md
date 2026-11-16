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

## Pendientes conocidos
- Ejecutar `scripts/evaluar_calidad_mlflow.py --llm openrouter` y `pytest -m openrouter` con una API key real.
- Validar códigos de insumo y renglones contra el Catálogo de Insumos de Guatecompras y el Manual del MINFIN.
- Autenticación institucional (SSO) en lugar de la clave compartida del Director.
- Checkpointer persistente de LangGraph si se requiere reanudar el mismo hilo tras reinicios.
