# compras-ti-gobierno

Sistema multiagente para redactar **Especificaciones Técnicas** sin marcas y emitir **Dictámenes
Técnicos** binarios ("SÍ CUMPLE" / "NO CUMPLE") en un Departamento de TI Gubernamental de Guatemala,
con trazabilidad SHA-256 encadenada y firma obligatoria del Director de TI.

## 🚀 Inicio rápido en 1 comando

Requisitos: Docker (con Compose) y una clave de [OpenRouter](https://openrouter.ai/keys).

```bash
cp .env.example .env            # 1) colocar la clave en OPENROUTER_API_KEY=  (LLM_PROVIDER=openrouter ya viene por defecto)
docker compose up -d --build    # 2) levanta los 7 servicios; migra y siembra roles, usuarios, insumos y RAG
```

Abra el frontend en **http://localhost:5173** e inicie sesión con cualquiera de los 5 usuarios de prueba
(usuario = código del rol; contraseña de desarrollo **`Pruebas.ComprasTI.2026`**, válida con `DJANGO_DEBUG=1` y
`USUARIOS_PRUEBA_PASSWORD` vacía):

| Usuario | Rol | Qué puede hacer |
|---|---|---|
| `admin` | Administrador | Usuarios y roles, base de conocimiento (RAG), catálogo de insumos, exportar bitácora |
| `analista_ti` | Analista de TI | Crea y procesa expedientes, insumos, justificación técnica, **firma técnica** |
| `directordti` | Director(a) de TI | **Visto Bueno** o devolución; dictámenes; aprueba justificaciones |
| `auditor` | Auditor | Consulta, verificación SHA-256 y **Exportar Bitácora** |
| `solicitante` | Solicitante | Carga oficios y consulta solo los propios |

Datos de la demostración en vivo (idempotente): plantilla institucional `.docx` activa + 2 expedientes
(flujo normal con marca justificada y escalamiento por Salida de Escape):

```bash
docker compose exec backend python scripts/cargar_demo_pitch.py --esperar 300
```

| Qué | Dónde |
|---|---|
| Frontend | `http://localhost:5173` |
| API / OpenAPI | `http://localhost:8000/api/docs` |
| MLflow (trazas, latencia, tokens, costo estimado, anti-sesgo) | `http://localhost:5000` |
| Exportar bitácora SHA-256 (auditor, admin) | `GET /api/expedientes/{id}/bitacora/exportar?formato=json\|txt` |
| Benchmark de 12 casos × 2 modelos | `docker compose run --rm backend python scripts/benchmark_modelos.py [--limite N]` → `docs/evidencia/impacto_medido_12_casos.md` |

> Sin `OPENROUTER_API_KEY` el stack levanta igual, pero los agentes no llaman a ningún LLM y cada expediente
> escala a revisión humana (Salida de Escape). MLflow es opcional en ejecución: si está apagado, las solicitudes
> continúan y solo se pierden las trazas (la bitácora SHA-256 sigue siendo la fuente de verdad).
> Licencia: [MIT](LICENSE).

- `CLAUDE.md` — arquitectura, reglas de gobernanza y convenciones (fuente de verdad para agentes).
- `DECISIONES.md` — registro de decisiones técnicas y pendientes conocidos.
- `docs/evidencia/` — salidas de pruebas, verificaciones en vivo y `metricas_exito.md`.

| Fase | Entregable |
|---|---|
| 1 | Modelos de gobernanza, bitácora SHA-256, semilla de insumos/RAG, docker-compose (7 servicios) |
| 2 | Extractor PDF/DOCX (docling → PyMuPDF/python-docx), exportador `.docx` oficial, servidor MCP con 4 herramientas |
| 3 | Grafos LangGraph con 9 roles (OpenRouter), eventos Kafka, trazas MLflow, Salida de Escape |
| 4 | API Django Ninja (carga, SSE, firma del Director, descargas) y frontend React de 3 pantallas |
| 5 | Suite de evaluación de 24 casos en MLflow, métricas de éxito y auditoría e2e del stack |

## Proveedor de LLM: Claude Code local (`claude-cli`) u OpenRouter

El proveedor por defecto es OpenRouter (`LLM_PROVIDER=openrouter`). Como alternativa de desarrollo
(`LLM_PROVIDER=claude-cli`) los agentes usan la sesión autenticada de **Claude Code** del equipo a
través de un puente local compatible con la API de OpenAI, que traduce cada llamada a `claude -p`:

```bash
# En el host (WSL), una sola vez:
python3 -m venv .venv && .venv/bin/pip install -r requirements-proxy.txt
# Encender el puente (escucha en 0.0.0.0:8085; exige el CLAUDE_PROXY_TOKEN de .env):
.venv/bin/python scripts/claude_cli_proxy.py          # equivale a: python scripts/claude_cli_proxy.py
# o en segundo plano:
setsid nohup .venv/bin/python scripts/claude_cli_proxy.py > ~/.cache/compras-ti/claude-proxy.log 2>&1 &
curl localhost:8085/health
```

Los contenedores `backend` y `agent-worker` lo alcanzan en `http://host.docker.internal:8085/v1`
(`extra_hosts: host-gateway`). Modelos: `CLAUDE_MODELO_PRINCIPAL=sonnet` (orquestador, expertos, evaluador,
revisor) y `CLAUDE_MODELO_AUDITOR=opus` (auditor anti-sesgo y validación cruzada); cualquier petición puede
forzar otro con la cabecera `X-Claude-Model: haiku|sonnet|opus`. Para usar OpenRouter: `LLM_PROVIDER=openrouter`
y `OPENROUTER_API_KEY` con saldo.

> El puente usa la suscripción personal de Claude Code y está pensado para desarrollo, evaluación y demostración
> en el equipo del desarrollador. Para un despliegue institucional use una API key (OpenRouter o la API de
> Anthropic) bajo las condiciones comerciales correspondientes (ver DECISIONES D-19).

## Inicio rápido (detallado)

```bash
cp .env.example .env            # ajustar CLAUDE_PROXY_TOKEN (o OPENROUTER_API_KEY), DIRECTOR_TOKEN y *_HOST_PORT
.venv/bin/python scripts/claude_cli_proxy.py &   # puente claude-cli (ver sección anterior)
docker compose up -d --build    # los 7 servicios deben quedar "healthy"
docker compose exec backend python backend/manage.py seed_datos_ti
curl http://localhost:${BACKEND_HOST_PORT:-8000}/api/health
python3 scripts/auditoria_e2e.py   # autoinspección completa del stack
```

Los puertos de la tabla son los de por defecto; en este equipo el `.env` usa `BACKEND_HOST_PORT=8010` y
`MLFLOW_HOST_PORT=5010` (ver DECISIONES D-01).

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
| `POST /api/expedientes/{id}/revision-director` | `aprobar_y_firmar` / `solicitar_correccion` (JWT `directordti` + cabecera `X-Director-Token` = `DIRECTOR_TOKEN` de `.env`; aprobar la especificación exige la firma técnica previa) |
| `GET /api/expedientes/{id}/especificacion.docx`, `GET /api/ofertas/{id}/dictamen.docx` | Word oficial (solo firmado) |

El frontend (`http://localhost:5173`) tiene tres pantallas: **Nuevo Proceso**, **Monitor Multiagente en Vivo**
y **Bandeja de Revisión y Firma del Director de TI** (v2: requiere iniciar sesión).

## v2 · Roles (RBAC), firma técnica → Visto Bueno e insumos condicionales

Toda la API (salvo `/api/health` y `/api/auth/login`) exige `Authorization: Bearer <jwt>`. El SSE y las
descargas `.docx` aceptan también `?token=` porque `EventSource` y los enlaces no envían cabeceras.

| Rol (`username` de prueba) | Puede |
|---|---|
| `admin` | CRUD de usuarios y roles, ABC de documentos RAG y de códigos de insumo; consulta |
| `analista_ti` | Crear/procesar expedientes y ofertas, seleccionar código de insumo, **firmar técnicamente** |
| `directordti` | **Vo.Bo.** final o devolución con observaciones; aprobar dictámenes y justificaciones técnicas de marcas |
| `auditor` | Consultar expedientes y dictámenes; verificar la bitácora SHA-256 |
| `solicitante` | Cargar el oficio inicial y consultar solo sus propios expedientes |

La migración `0005` siembra los 5 roles y un usuario por rol. Contraseña: `USUARIOS_PRUEBA_PASSWORD` de `.env`;
si está vacía y `DJANGO_DEBUG=1`, la de desarrollo `Pruebas.ComprasTI.2026`; en producción quedan sin contraseña
utilizable hasta que el admin la asigne. **Cámbiela antes de exponer el sistema.**

| Método y ruta | Uso |
|---|---|
| `POST /api/auth/login`, `GET /api/auth/me` | Token JWT (HS256, `JWT_EXPIRACION_MINUTOS`) y usuario/permisos |
| `GET/POST /api/usuarios`, `GET/PUT/DELETE /api/usuarios/{id}` | Admin; `DELETE` = baja lógica; cambiar la contraseña invalida los tokens |
| `GET/POST /api/roles`, `GET/PUT/DELETE /api/roles/{id}`, `GET /api/roles/permisos` | Admin; los 5 roles base no se borran ni cambian permisos |
| `POST /api/expedientes/{id}/firmar` | Solo `analista_ti` → `pendiente_visto_bueno` (sella el hash del borrador) |
| `POST /api/expedientes/{id}/visto-bueno` `{aprobado, observaciones}` | Solo `directordti`, tras la firma: `aprobado` o `en_revision` |
| `PUT /api/expedientes/{id}/insumo` `{codigo_insumo, justificacion}` | El analista elige (o retira, si es opcional) el código antes de firmar |
| `GET/POST /api/insumos`, `GET/PUT/DELETE /api/insumos/{id}` | Admin y analista; `DELETE` = baja lógica |
| `GET /api/insumos/sugerencias?q=…&categoria=…` | Top 5 con descripción y puntaje (0–1) para el menú de selección |
| `GET/POST /api/rag/documentos`, `GET/PUT/DELETE /api/rag/documentos/{id}` | Admin; ABC con indexación vectorial (ver abajo) |
| `GET /api/rag/documentos/{id}/fragmentos`, `POST …/{id}/reindexar`, `GET /api/rag/buscar?q=…` | Admin; vectores del índice y búsqueda híbrida |
| `GET/PUT /api/expedientes/{id}/justificacion-tecnica`, `POST …/aprobar` | `analista_ti` y `directordti` (`justificaciones.gestionar`) |

**Regla condicional del código de insumo:** el orquestador clasifica la compra en `equipo_computo`, `accesorios`,
`software_licencias` o `desarrollo_servicios` (determinista por vocabulario; la propuesta del LLM solo decide
si el vocabulario no es concluyente). Hardware ⇒ código obligatorio (sin código confiable: Salida de Escape).
Software y servicios ⇒ se busca un código aplicable, pero su ausencia no bloquea el flujo ni la firma.

## v2 · Bloque C — Documento final desde la plantilla institucional y frontend completo

`POST /api/expedientes/{id}/generar-documento` `{formato: "docx"|"pdf", tipo: "especificacion"|"dictamen", oferta_id?}`
(permiso `plantillas.generar`, rol `analista_ti`) toma la plantilla institucional activa de la Base de Conocimiento
(`plantilla_especificacion` / `plantilla_dictamen`, DOCX o Markdown, con `metadatos.plantilla_institucional = true`
o marcadores `{{…}}`; sin plantilla cargada usa la integrada) y la llena con los datos **aprobados** (requiere Firma
Técnica + Vo.Bo.). Marcadores en línea: `{{codigo_expediente}}`, `{{titulo}}`, `{{unidad_requirente}}`,
`{{fecha_emision}}`, `{{codigo_insumo}}`, `{{garantia}}`… Bloques en párrafo propio: `{{TABLA_CARACTERISTICAS}}`,
`{{BLOQUE_INSUMO}}` (o "No aplica" si la categoría lo hace opcional), `{{SLAS}}`, `{{ANEXO_JUSTIFICACION}}`,
`{{TABLA_EVALUACION}}`, `{{RESULTADO_DICTAMEN}}` y `{{BLOQUE_FIRMAS}}` (siempre al pie: nombre, rol y fecha de la
Firma Técnica y del Vo.Bo., más el hash de verificación de la bitácora). Fuera del anexo de justificación, el
documento no puede nombrar marcas (409). Cada generación queda en la bitácora con el SHA-256 del archivo
(cabeceras `X-Hash-Verificacion`, `X-Hash-Documento`, `X-Plantilla-Id`).

El frontend muestra solo las pantallas que el rol permite: **Nuevo proceso** (solicitante, analista), **Monitor**,
**Expedientes y firmas** (sugerencias de código de insumo con indicador obligatorio/opcional, panel de
Justificación Técnica con segregación, *Firmar Expediente*, *Dar Visto Bueno* / *Devolver con observaciones*,
*Descargar Plantilla Final*), **Base de conocimiento** (admin), **Catálogo de insumos** (admin, analista) y
**Usuarios y roles** (admin).

## v2 · Bloque B — Justificación Técnica de marcas y ABC vectorial RAG

**Marcas en el oficio.** El oficio puede pedir, p. ej., "licencias Microsoft 365 E5" o "switches compatibles con la
infraestructura actual". El orquestador detecta la marca (con su modelo) y, en lugar de rechazar, abre el subflujo
`agente_justificacion_tecnica`: documenta el motivo que consta en el oficio (sin inventarlo) y traduce cada marca a
un requisito funcional neutral ("licenciamiento de productividad y seguridad en la nube con integración nativa y
sincronización directa con el tenant de identidad institucional vigente"). La marca vive **solo** en el anexo
`JustificacionTecnica` del expediente, sellado en la bitácora; la Especificación Técnica y el Dictamen salen
**100 % sin marcas** (auditoría anti-sesgo en modo estricto, también sobre la matriz del dictamen y antes de cada
`.docx`). Secuencia: el agente propone → `analista_ti`/`directordti` editan → otra persona aprueba (segregación) →
recién entonces procede la firma técnica. Tras la firma el anexo no se modifica.

**ABC RAG.** `POST /api/rag/documentos` (multipart: `titulo`, `tipo_documento` = `normativa` |
`plantilla_especificacion` | `plantilla_dictamen` | `guia_tecnica`, `version`, `area_tecnica`, `metadatos` JSON y
`archivo` PDF/DOCX/Markdown o `contenido_markdown`) extrae el texto, lo fragmenta (~900 caracteres con
solapamiento y página) e inserta un vector por fragmento en `FragmentoDocumentoRAG` (pgvector HNSW + GIN trigram)
con metadatos `documento_id`, `tipo_documento`, … `PUT` reemplaza el archivo o los metadatos y re-indexa; `DELETE`
desactiva y **purga** los vectores (`?definitivo=true` borra el registro). Los agentes solo recuperan documentos
activos e indexados. Sustituye a `/api/documentos-rag` del Bloque A (misma tabla).

## Evaluación de calidad y auditoría (Fase 5)

```bash
# Suite de 24 casos: 12 especificaciones (marcas ocultas, códigos de insumo capciosos) y 12 ofertas
# (exactas, superiores, incumplidas y casos que deben activar la Salida de Escape).
# Registra la corrida en MLflow (experimento "compras-ti-evaluacion") y escribe docs/evidencia/metricas_exito.md
docker compose run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e MCP_URL=http://mcp-server:8765/mcp \
    -e MLFLOW_HOST_PORT=5010 backend python scripts/evaluar_calidad_mlflow.py --llm claude-cli   # u openrouter / simulado

# Autoinspección e2e desde el host (solo Python estándar): servicios healthy, puente activo, flujos de
# Especificación y Dictamen de principio a fin por la API, modelos reales en la bitácora, Kafka y MLflow.
python3 scripts/auditoria_e2e.py --llm claude-cli --salida docs/evidencia/auditoria_e2e.txt

# Pruebas con LLM real (consumen cuota; se omiten en la suite normal)
./scripts/run_tests.sh -m llm_real
```

| Métrica de éxito | Línea base | Objetivo | Último resultado (`docs/evidencia/metricas_exito.md`, modo simulado) |
|---|---|---|---|
| a) Errores en dictámenes técnicos | 2 de cada 10 | ≤ 0.5 de cada 10 | 0 de cada 10 (12 dictámenes; límite superior 95 %: 2.2 de cada 10) |
| b) Exactitud de códigos de insumo | — | ≥ 95 % | 100 % (12/12) |
| c) Tiempo y costo por expediente | — | medición | ≈ 0.9 s sin LLM; tokens/USD reales pendientes de saldo en OpenRouter |

> Para *demostrar* estadísticamente ≤ 0.5 de cada 10 (95 %) se requieren ≥ 59 dictámenes sin error (DECISIONES D-18).

> **Importante:** sin `OPENROUTER_API_KEY` la evaluación y la auditoría usan el modo `simulado` (agentes
> deterministas, `backend/agentes/simulado.py`): herramientas MCP, controles, bitácora, Kafka y MLflow son
> reales, pero no se mide la calidad de un LLM ni su latencia. Con la key configurada, repetir con
> `--llm openrouter` para obtener las cifras definitivas. El agent-worker nunca usa el modo simulado por sí solo;
> se invoca explícitamente con `manage.py ejecutar_flujo_agentes --llm simulado`.

## Pruebas

```bash
./scripts/run_tests.sh                 # PostgreSQL real dentro de Docker (suite completa)
DJANGO_DB_ENGINE=sqlite pytest         # modo rápido sin Docker (omite pruebas exclusivas de PostgreSQL)
./scripts/run_tests.sh -m llm_real     # pruebas con LLM real (claude-cli u OpenRouter; solo bajo demanda)
```

> Los códigos de insumo y renglones de la semilla son ilustrativos; validarlos contra el Catálogo de
> Insumos de Guatecompras y el Manual de Clasificaciones Presupuestarias antes de un uso real.
