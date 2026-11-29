# CLAUDE.md — compras-ti-gobierno

Sistema multiagente de grado producción para un Departamento de TI Gubernamental de Guatemala que
automatiza (1) la redacción de **Especificaciones Técnicas** sin marcas y (2) la emisión de
**Dictámenes Técnicos** de evaluación de ofertas con calificación binaria **"SÍ CUMPLE" / "NO CUMPLE"**.

Este archivo es la fuente de verdad para cualquier agente (humano o IA) que trabaje en el repositorio.

## 1. Arquitectura

```
                 ┌────────────┐   REST (Django Ninja)   ┌──────────────────────────┐
  Usuario ──────►│  frontend  │────────────────────────►│ backend (Django 5)       │
  (Director TI)  │ React+Vite │                         │  core: modelos, bitácora │
                 └────────────┘                         │  documentos: extractor,  │
                                                        │  exportador .docx        │
                                                        └─────┬───────────┬────────┘
                                         eventos (Kafka KRaft)│           │ ORM
                                                        ┌─────▼──────┐ ┌──▼──────────────────┐
                                                        │agent-worker│ │ db: PostgreSQL 16 + │
                                                        │ (LangGraph)│ │ pgvector + pg_trgm  │
                                                        └─────┬──────┘ └──▲──────────────────┘
                                          herramientas MCP    │           │
                                                        ┌─────▼──────┐    │
                                                        │ mcp-server │────┘
                                                        │ (FastMCP)  │
                                                        └────────────┘
                     mlflow: trazas de prompts, modelos, tokens y latencias por expediente
```

| Servicio       | Responsabilidad                                                                 |
|----------------|---------------------------------------------------------------------------------|
| `db`           | PostgreSQL 16 con extensiones `vector` (pgvector) y `pg_trgm` (búsqueda léxica). |
| `kafka`        | Bus de eventos de un solo nodo en modo KRaft (sin ZooKeeper).                    |
| `mlflow`       | Registro de corridas de agentes (modelo, tokens, latencia, artefactos).          |
| `mcp-server`   | Herramientas **deterministas** (búsqueda de insumos, auditoría de sesgo, RAG, regla de producto superior). |
| `backend`      | Django 5 + Django Ninja: API, admin de auditoría, modelos de gobernanza.         |
| `agent-worker` | Misma imagen que `backend`; consume eventos Kafka y ejecuta los agentes.         |
| `frontend`     | React + Vite + TypeScript + TailwindCSS.                                         |

Estructura de carpetas:

- `backend/` — proyecto Django (`config/`), app `core/` (modelos, API, comandos) y `documentos/` (extractor y exportador).
- `mcp_server/` — servidor MCP y lógica de herramientas deterministas.
- `frontend/` — SPA React.
- `docker/` — Dockerfiles e scripts de inicialización de servicios.
- `tests/` — suites `pytest` por fase (`test_faseN_*.py`).
- `scripts/` — utilidades de desarrollo (ejecutar pruebas, levantar entorno).
- `docs/evidencia/` — bitácoras de ejecución de pruebas y capturas para auditoría.

Módulos clave:

| Ruta | Contenido |
|---|---|
| `backend/core/models.py` | 9 modelos (incl. `Rol`/`Usuario`, `FragmentoDocumentoRAG`, `JustificacionTecnica`); `CategoriaCompra` + `codigo_insumo_obligatorio`; `registrar_paso_bitacora` (con `usuario`/`accion`), `sellar_dictamen`, `verificar_integridad_expediente`; v2·B: `sellar_justificacion`/`verificar_sello_justificacion`, `motivo_sin_firma_tecnica` |
| `backend/core/rag.py` | v2·B · fragmentación, indexación (un vector por fragmento) y purga de documentos RAG |
| `backend/servicios/generador_plantilla.py` | v2·C · llena la plantilla institucional activa (DOCX/Markdown de `/api/rag/documentos`) con los datos aprobados → `.docx`/`.pdf`; anexo de justificación, firmas al pie (Firma Técnica + Vo.Bo.) y hash de verificación; anti-sesgo fuera del anexo; `POST /api/expedientes/{id}/generar-documento` (`plantillas.generar`) |
| `backend/api/rag.py` · `justificaciones.py` | v2·B · ABC `/api/rag/documentos` (admin) con re-indexación/purga y `/api/rag/buscar`; anexo `/api/expedientes/{id}/justificacion-tecnica` (+ `/aprobar`) (`analista_ti`, `directordti`) |
| `backend/core/rbac.py` | v2 · catálogo de permisos, 5 roles base + usuarios de prueba (`sembrar_roles_y_usuarios`), JWT HS256, `exigir_permiso` / `exigir_rol` |
| `backend/api/auth.py` · `administracion.py` · `catalogos.py` | v2 · `/api/auth/login|me`; CRUD `/api/usuarios`, `/api/roles` (admin); ABC `/api/insumos` + `/api/insumos/sugerencias` (admin, analista_ti) |
| `backend/core/embeddings.py` | Embeddings deterministas de 384 dims (feature hashing), sustituibles por un modelo real |
| `backend/core/eventos.py` | Publicación/consumo de eventos Kafka (`expedientes.eventos`) |
| `backend/documentos/extractor.py` | PDF/DOCX → secciones Markdown con página (docling → fallback PyMuPDF/python-docx) |
| `backend/documentos/exportador.py` | `.docx` oficiales: Especificación Técnica y Dictamen Técnico con bloque de firma + hash |
| `mcp_server/herramientas.py` | Lógica determinista de las 4 herramientas MCP |
| `mcp_server/server.py` | Servidor FastMCP (`stdio` o `streamable-http` en `:8765/mcp`) |
| `backend/agentes/esquemas.py` | Contratos Pydantic de los 9 roles con bloque obligatorio `salida_de_escape` / `motivo_escape` |
| `backend/agentes/infraestructura.py` | `ChatOpenRouter`, cliente MCP, publicador Kafka, MLflow autolog, `instrumentar` (bitácora + evento por nodo) |
| `backend/agentes/grafo_especificacion.py` | Orquestador → [Justificación Técnica si el oficio nombra marcas] → Experto (×4) → Gestor de insumos → Auditor anti-sesgo (≤ 2 re-redacciones; exige el anexo sellado) → Revisor final → pausa |
| `backend/agentes/grafo_dictamen.py` | Evaluador de ofertas (cita de página verificada + regla de producto superior + validación cruzada + neutralización de marcas y bloqueo anti-sesgo) → Revisor final → pausa |
| `backend/api/endpoints.py` | API Ninja (JWT obligatorio): carga de oficios/ofertas → Kafka, consulta por visibilidad de rol, bitácora, SSE `/stream` (`?token=`), `firmar` (analista_ti) → `visto-bueno` (directordti), `PUT /insumo`, `revision-director` (dictámenes; JWT directordti + `X-Director-Token`), descargas `.docx` |
| `frontend/src/pantallas/` | Navegación por permisos de los 5 roles: Nuevo Proceso · Monitor Multiagente (SSE) · Expedientes y firmas (sugerencias de insumo, Justificación Técnica, Firmar / Vo.Bo. / Devolver, Descargar Plantilla Final) · Base de conocimiento (ABC RAG) · Catálogo de insumos · Usuarios y roles |
| `scripts/claude_cli_proxy.py` | Puente local OpenAI-compatible → `claude -p` (proveedor `LLM_PROVIDER=claude-cli`, puerto 8085, token obligatorio) |
| `backend/agentes/simulado.py` | Agentes deterministas (modo `simulado`, sin API key) para evaluación y auditoría |
| `scripts/evaluar_calidad_mlflow.py` | Suite de 12 casos → MLflow + `docs/evidencia/metricas_exito.md` |
| `scripts/auditoria_e2e.py` | Autoinspección del stack (servicios healthy, flujos e2e, Kafka, MLflow) |
| `backend/agentes/comun.py` | Revisor final (Proxy DTI), pausa `interrupt` para el Director, Salida de Escape, ejecución/reanudación |

Herramientas MCP: `buscar_codigo_insumo` (acepta `categoria_compra`), `auditar_sesgo_y_marcas`,
`consultar_plantillas_rag`, `verificar_regla_producto_superior`. Si devuelven `requiere_revision_humana` /
`salida_de_escape`, el agente debe activar la Salida de Escape en lugar de decidir por su cuenta.
`clasificar_categoria_compra`, `sugerir_codigos_insumo`, `detectar_marcas`, `neutralizar_marcas` y
`buscar_fragmentos_rag` (también en `mcp_server/herramientas.py`) son deterministas y se usan en proceso
(agentes y API); no amplían el contrato de 4 herramientas MCP. `auditar_sesgo_y_marcas` es **estricto** por
defecto (ninguna marca, ni en `excepciones_compatibilidad`).

Roles (v2, tabla `roles`, sembrados por la migración `0005` y `seed_datos_ti`, un usuario de prueba por rol con
`username` = código): `admin` (usuarios, roles, ABC RAG e insumos), `analista_ti` (crea/procesa expedientes,
selecciona insumos, justificaciones técnicas, **firma técnica**), `directordti` (**Vo.Bo.** o devolución; dictámenes;
justificaciones técnicas), `auditor` (consulta y
verificación SHA-256), `solicitante` (carga oficios y consulta solo los propios).

## 2. Reglas de gobernanza (NO negociables)

1. **Trazabilidad estricta.** Toda acción de un agente se registra en `BitacoraGobernanza`, que es
   *append-only*. Cada registro guarda `hash_actual = SHA-256(hash_previo + expediente_id + agente_rol + json(salida_estructurada))`
   encadenado al registro anterior del mismo expediente (el primero usa 64 ceros como génesis).
   `BitacoraGobernanza.verificar_integridad_expediente(expediente_id)` debe devolver `True` antes de
   emitir cualquier documento final. Nunca se edita ni se borra un registro de bitácora.
2. **Revisión humana obligatoria.** Ningún documento se considera oficial hasta que el **Director de TI**
   lo revise y apruebe (`aprobado_por_director=True`, `fecha_firma_director`, `hash_firma_director`).
   Los agentes solo producen *borradores* en estado `PENDIENTE_REVISION_DIRECTOR`. La especificación sigue la
   secuencia obligatoria **firma técnica** (`analista_ti` → `pendiente_visto_bueno`, sella el hash del borrador)
   → **Vo.Bo.** (`directordti` → `aprobado`, o `en_revision` con observaciones y la firma queda sin efecto).
   Quien firma no puede dar el Vo.Bo. Cada acción humana se registra en bitácora con `usuario`, `rol_usuario`
   y `accion`, copiados en `salida_estructurada['actor_humano']` para quedar cubiertos por el hash.
3. **Cero alucinaciones.**
   - **RAG**: las especificaciones y dictámenes se fundamentan en `DocumentoPrecedenteRAG` y
     `CatalogoInsumo`; cada afirmación de un dictamen cita `pagina_evidencia` de la oferta.
   - **Validación cruzada de 2 modelos**: `MODELO_PRINCIPAL` redacta/evalúa y `MODELO_AUDITOR` verifica;
     si discrepan, no se emite dictamen automático.
   - **Salida de Escape**: ante ambigüedad, evidencia faltante, discrepancia entre modelos o fallo de
     herramientas, el agente activa `salida_de_escape_activa=True`, documenta `motivo_salida_escape`
     y el expediente pasa a `ESCAPE_HUMANO`. Es preferible escalar que inventar.
4. **Documentos finales sin marcas.** La Especificación Técnica y el Dictamen nunca mencionan marcas ni modelos
   (`auditar_sesgo_y_marcas` en modo estricto). El oficio inicial SÍ puede nombrarlos: se abre el subflujo de
   **Justificación Técnica** (anexo `JustificacionTecnica` sellado en bitácora, aprobado con segregación antes de
   la firma técnica) y cada marca se traduce a requisitos funcionales y de interoperabilidad neutrales.
   `EjecucionGrafo.reanudar` tampoco aprueba sin la firma técnica previa del `analista_ti`.
5. **Regla condicional del código de insumo.** El orquestador clasifica la compra (`equipo_computo`,
   `accesorios`, `software_licencias`, `desarrollo_servicios`). Hardware (equipo/accesorios, o sin clasificar) ⇒
   código **obligatorio** (sin código confiable ⇒ Salida de Escape; no se firma sin código). Software/servicios ⇒
   código **opcional**: se busca, pero su ausencia no bloquea ni escala.
6. **Regla de producto superior.** Una característica ofertada que supera el mínimo exigido se califica
   `SUPERA_VALIDO` y cuenta como cumplimiento. Dictamen binario: `SI_CUMPLE` solo si todos los ítems son
   `CUMPLE` o `SUPERA_VALIDO`; un solo `NO_CUMPLE` produce `NO_CUMPLE`.
7. **Datos sensibles y acceso.** Secretos solo en `.env` (nunca en Git). Las ofertas se tratan como información
   confidencial del proceso de compra. Toda ruta de la API (salvo `/api/health` y `/api/auth/login`) exige JWT;
   las pruebas usan los usuarios de prueba vía `tests/conftest.py` (`client` = `analista_ti`, `auth_de("<rol>")`).

## 3. Convenciones de código

- Python 3.12, Django 5, tipado con anotaciones, `pydantic>=2` para contratos de agentes.
- Herramientas deterministas (sin LLM) viven en `mcp_server/herramientas.py` y son puras/testeables.
- **Commits atómicos** con [Conventional Commits](https://www.conventionalcommits.org/es/):
  `feat(core): ...`, `fix(mcp): ...`, `test(documentos): ...`, `docs: ...`, `chore(docker): ...`.
- **Pruebas en `pytest`** (`pytest-django`). Todo cambio incluye pruebas; la rama `main` siempre en verde.
  - Completo (PostgreSQL real): `./scripts/run_tests.sh`
  - Rápido (SQLite, sin Docker): `DJANGO_DB_ENGINE=sqlite pytest` (omite pruebas exclusivas de PostgreSQL).
- Los comandos `docker compose run` sobre el bind mount se ejecutan con `--user "$(id -u):$(id -g)"`
  para no dejar archivos propiedad de root en el repositorio.
- Textos de dominio, modelos y mensajes en español; identificadores sin tildes.
- Las evidencias de ejecución de pruebas se guardan en `docs/evidencia/`.
