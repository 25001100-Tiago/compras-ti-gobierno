// Cliente tipado de la API Django Ninja (/api). En desarrollo, Vite hace proxy de /api al backend.

export type Calificacion = "CUMPLE" | "SUPERA_VALIDO" | "NO_CUMPLE";
export type Dictamen = "PENDIENTE" | "SI_CUMPLE" | "NO_CUMPLE";
export type EstadoExpediente =
  | "RECIBIDO"
  | "EN_PROCESO_AGENTES"
  | "PENDIENTE_REVISION_DIRECTOR"
  | "OBSERVADO_POR_DIRECTOR"
  | "APROBADO_Y_FIRMADO"
  | "ESCAPE_HUMANO"
  // v2 — firma técnica (analista_ti) → Visto Bueno (directordti)
  | "pendiente_visto_bueno"
  | "aprobado"
  | "en_revision";

export type CodigoRol = "admin" | "analista_ti" | "directordti" | "auditor" | "solicitante";

export interface Usuario {
  id: number;
  username: string;
  nombre_completo: string;
  email: string;
  rol: CodigoRol | string;
  rol_nombre: string;
  permisos: string[];
}

interface Sesion {
  token: string;
  expira_en: string;
  usuario: Usuario;
}

// La sesión vive en sessionStorage (se borra al cerrar la pestaña).
const CLAVE_SESION = "compras-ti.sesion";
export const EVENTO_SESION_EXPIRADA = "compras-ti:sesion-expirada";

export function sesionActual(): Sesion | null {
  try {
    const sesion = JSON.parse(sessionStorage.getItem(CLAVE_SESION) ?? "null") as Sesion | null;
    return sesion && new Date(sesion.expira_en) > new Date() ? sesion : null;
  } catch {
    return null;
  }
}

export function cerrarSesion(): void {
  sessionStorage.removeItem(CLAVE_SESION);
}

/** Agrega ?token= a URLs que el navegador abre sin cabeceras (EventSource, enlaces de descarga). */
export function conToken(url: string): string {
  const token = sesionActual()?.token;
  return token ? `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}` : url;
}

export interface Paso {
  paso_numero: number;
  agente_rol: string;
  fase: string;
  fase_ui: number;
  oferta_id: number | null;
  modelo_llm: string;
  tokens_entrada: number;
  tokens_salida: number;
  latencia_ms: number;
  hash_previo: string;
  hash_actual: string;
  salida_de_escape: boolean;
  motivo_escape: string | null;
  entrada_resumen: Record<string, unknown>;
  salida_estructurada: Record<string, unknown>;
  creado_en: string;
}

export interface ItemMatriz {
  requisito: string;
  especificacion_minima: string;
  ofertado_por_proveedor: string | null;
  pagina_evidencia: number | string | null;
  calificacion_item: Calificacion;
  justificacion?: string;
}

export interface Oferta {
  id: number;
  nombre_proveedor: string;
  nit_proveedor: string;
  monto_ofertado_gtq: string;
  dictamen_binario: Dictamen;
  dictamen_display: string;
  matriz_evaluacion: ItemMatriz[];
  salida_de_escape_activa: boolean;
  motivo_salida_escape: string;
  aprobado_por_director: boolean;
  hash_dictamen_final: string;
  pendiente_director: boolean;
  url_dictamen_docx: string | null;
  creado_en: string;
}

export interface Caracteristica {
  caracteristica: string;
  especificacion_minima: string;
}

export interface Borrador {
  titulo?: string;
  descripcion_bien?: string;
  cantidad?: number | null;
  unidad_medida?: string;
  justificacion?: string;
  caracteristicas?: Caracteristica[];
  garantia?: string;
  slas?: string[];
  condiciones_entrega?: string;
  precedentes_citados?: string[];
}

export interface ExpedienteResumen {
  id: number;
  codigo_expediente: string;
  unidad_requirente: string;
  estado: EstadoExpediente;
  estado_display: string;
  area_tecnica: string;
  salida_de_escape_activa: boolean;
  motivo_salida_escape: string;
  aprobado_por_director: boolean;
  fecha_firma_director: string | null;
  hash_firma_director: string;
  creado_en: string;
  actualizado_en: string;
  titulo: string;
  ofertas_total: number;
  ofertas_pendientes_director: number;
  ofertas_en_escape: number;
  // v2
  categoria_compra: string;
  codigo_insumo_obligatorio: boolean;
  firmado_por: { id: number; username: string; nombre_completo: string } | null;
  fecha_firma: string | null;
  visto_bueno_por: { id: number; username: string; nombre_completo: string } | null;
  fecha_visto_bueno: string | null;
  observaciones_visto_bueno: string;
}

export interface ExpedienteDetalle extends ExpedienteResumen {
  oficio_solicitud_texto: string;
  borrador_especificacion: Borrador;
  insumo: { codigo_insumo: string; nombre: string; renglon_presupuestario: string } | null;
  auditoria_antisesgo_aprobada: boolean;
  observaciones_antisesgo: string[];
  ofertas: Oferta[];
  integridad_bitacora: boolean;
  url_especificacion_docx: string | null;
  justificacion_tecnica: ResumenJustificacion | null;
}

// --------------------------------------------------------------------------- v2 · administración
export interface UsuarioAdmin {
  id: number;
  username: string;
  nombre_completo: string;
  email: string;
  rol: string;
  rol_nombre?: string;
  activo: boolean;
  ultimo_acceso?: string | null;
  [clave: string]: unknown;
}

export interface RolAdmin {
  id: number;
  codigo: string;
  nombre: string;
  descripcion: string;
  permisos: string[];
  es_sistema: boolean;
  usuarios: number;
}

export interface Insumo {
  id: number;
  codigo_insumo: string;
  nombre: string;
  renglon_presupuestario: string;
  area_tecnica: string;
  categoria_compra: string;
  codigo_obligatorio: boolean;
  descripcion_tecnica: string;
  atributos_obligatorios: Record<string, unknown>;
  activo: boolean;
}

export interface SugerenciaInsumo {
  id: number;
  codigo_insumo: string;
  nombre: string;
  descripcion_tecnica: string;
  renglon_presupuestario: string;
  area_tecnica: string;
  categoria_compra: string;
  puntaje: number;
}

export interface DocumentoRAG {
  id: number;
  titulo: string;
  tipo_documento: "normativa" | "plantilla_especificacion" | "plantilla_dictamen" | "guia_tecnica" | string;
  area_tecnica: string;
  version: string;
  nombre_archivo: string;
  estado_indexacion: "pendiente" | "indexado" | "error" | "purgado" | string;
  activo: boolean;
  creado_por: { id: number; username: string; nombre_completo: string } | null;
  fecha_carga: string;
  fecha_actualizacion: string;
  fecha_indexacion: string | null;
  total_fragmentos: number;
  metadatos: Record<string, unknown>;
  contenido_markdown?: string;
}

export interface FragmentoRAG {
  numero: number;
  pagina: number | null;
  contenido: string;
  metadatos: Record<string, unknown>;
  dimension_embedding: number;
}

export interface ResumenJustificacion {
  id: number;
  estado: EstadoJustificacion;
  estado_display: string;
  marcas_detectadas: string[];
  sellada: boolean;
  url: string;
}

export type EstadoJustificacion = "pendiente" | "propuesta" | "documentada" | "aprobada";

export interface RequisitoNeutral {
  marca: string;
  requisito_funcional: string;
}

export interface Justificacion {
  id: number;
  expediente_id: number;
  estado_expediente: string;
  editable: boolean;
  estado: EstadoJustificacion;
  estado_display: string;
  marcas_detectadas: { marca: string; fragmento: string }[];
  motivo_tecnico: string;
  categoria_motivo: string;
  requisitos_neutrales: RequisitoNeutral[];
  propuesta_por_agente: boolean;
  version: number;
  actualizado_por: { id: number; username: string; nombre_completo: string } | null;
  aprobado_por: { id: number; username: string; nombre_completo: string } | null;
  fecha_aprobacion: string | null;
  hash_contenido: string;
  sello: { hash_bitacora: string | null; paso_numero: number | null; accion: string | null; verificado: boolean };
  integridad_bitacora: boolean;
}

export interface DocumentoDescargado {
  nombre: string;
  hashVerificacion: string;
  hashDocumento: string;
  origenPlantilla: string;
}

export interface Bitacora {
  expediente_id: number;
  integridad_bitacora: boolean;
  pasos: Paso[];
}

export interface ProcesoCreado {
  expediente_id: number;
  oferta_id: number | null;
  codigo_expediente: string;
  estado: string;
  evento_publicado: boolean;
  caracteres_extraidos: number;
  url_stream: string;
}

export interface RevisionDirectorIn {
  accion: "aprobar_y_firmar" | "solicitar_correccion";
  nombre_director: string;
  observaciones: string;
  oferta_id: number | null;
}

export interface RevisionDirectorOut {
  expediente_id: number;
  oferta_id: number | null;
  accion: string;
  estado: string;
  hash_bitacora: string;
  hash_firma_director: string;
  integridad_bitacora: boolean;
  evento_publicado: boolean;
  url_descarga: string | null;
}

export class ErrorApi extends Error {
  constructor(
    public estado: number,
    mensaje: string,
  ) {
    super(mensaje);
  }
}

async function crudo(url: string, init?: RequestInit): Promise<Response> {
  const cabeceras = new Headers(init?.headers);
  const token = sesionActual()?.token;
  if (token) cabeceras.set("Authorization", `Bearer ${token}`);
  const respuesta = await fetch(url, { ...init, headers: cabeceras });
  if (respuesta.status === 401 && token) {
    cerrarSesion();
    window.dispatchEvent(new Event(EVENTO_SESION_EXPIRADA));
  }
  if (!respuesta.ok) {
    let detalle = `HTTP ${respuesta.status}`;
    try {
      const cuerpo = (await respuesta.json()) as { detail?: unknown };
      if (typeof cuerpo.detail === "string") detalle = cuerpo.detail;
      else if (cuerpo.detail) detalle = JSON.stringify(cuerpo.detail);
    } catch {
      /* respuesta sin JSON */
    }
    throw new ErrorApi(respuesta.status, detalle);
  }
  return respuesta;
}

async function solicitar<T>(url: string, init?: RequestInit): Promise<T> {
  const respuesta = await crudo(url, init);
  return (respuesta.status === 204 ? null : await respuesta.json()) as T;
}

const json = (metodo: string, cuerpo: unknown): RequestInit => ({
  method: metodo,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(cuerpo),
});

/** Descarga un archivo devuelto por la API (POST con cuerpo JSON) sin exponer el token en la URL. */
async function descargar(url: string, cuerpo: unknown): Promise<DocumentoDescargado> {
  const respuesta = await crudo(url, json("POST", cuerpo));
  const disposicion = respuesta.headers.get("Content-Disposition") ?? "";
  const nombre = /filename="([^"]+)"/.exec(disposicion)?.[1] ?? "documento";
  const enlace = document.createElement("a");
  enlace.href = URL.createObjectURL(await respuesta.blob());
  enlace.download = nombre;
  document.body.appendChild(enlace);
  enlace.click();
  enlace.remove();
  setTimeout(() => URL.revokeObjectURL(enlace.href), 10_000);
  return {
    nombre,
    hashVerificacion: respuesta.headers.get("X-Hash-Verificacion") ?? "",
    hashDocumento: respuesta.headers.get("X-Hash-Documento") ?? "",
    origenPlantilla: respuesta.headers.get("X-Plantilla-Origen") ?? "",
  };
}

/** Descarga la exportación de la bitácora SHA-256 (GET autenticado; roles auditor y admin). */
async function descargarBitacora(expedienteId: number, formato: "json" | "txt"): Promise<string> {
  const respuesta = await crudo(`/api/expedientes/${expedienteId}/bitacora/exportar?formato=${formato}`);
  const disposicion = respuesta.headers.get("Content-Disposition") ?? "";
  const nombre = /filename="([^"]+)"/.exec(disposicion)?.[1] ?? `bitacora_${expedienteId}.${formato}`;
  const enlace = document.createElement("a");
  enlace.href = URL.createObjectURL(await respuesta.blob());
  enlace.download = nombre;
  document.body.appendChild(enlace);
  enlace.click();
  enlace.remove();
  setTimeout(() => URL.revokeObjectURL(enlace.href), 10_000);
  return nombre;
}

const consulta = (filtros: Record<string, string | boolean | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(filtros)) if (v !== undefined && v !== "" && v !== false) q.set(k, String(v));
  return q.toString();
};

export const api = {
  exportarBitacora: descargarBitacora,
  iniciarSesion: async (username: string, password: string): Promise<Sesion> => {
    const r = await solicitar<{ access_token: string; expira_en: string; usuario: Usuario }>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const sesion = { token: r.access_token, expira_en: r.expira_en, usuario: r.usuario };
    sessionStorage.setItem(CLAVE_SESION, JSON.stringify(sesion));
    return sesion;
  },
  firmarExpediente: (id: number) =>
    solicitar<{ estado: string; hash_firma: string; hash_bitacora: string }>(`/api/expedientes/${id}/firmar`, { method: "POST" }),
  salud: () => solicitar<{ status: string; insumos: number; precedentes: number }>("/api/health"),
  crearExpediente: (datos: FormData) => solicitar<ProcesoCreado>("/api/expedientes", { method: "POST", body: datos }),
  crearOferta: (datos: FormData) => solicitar<ProcesoCreado>("/api/ofertas", { method: "POST", body: datos }),
  listarExpedientes: (filtro: { bandeja?: boolean; aprobados?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (filtro.bandeja) q.set("bandeja", "true");
    if (filtro.aprobados) q.set("aprobados", "true");
    return solicitar<ExpedienteResumen[]>(`/api/expedientes?${q.toString()}`);
  },
  expediente: (id: number) => solicitar<ExpedienteDetalle>(`/api/expedientes/${id}`),
  bitacora: (id: number) => solicitar<Bitacora>(`/api/expedientes/${id}/bitacora`),
  revisionDirector: (id: number, cuerpo: RevisionDirectorIn, clave: string) =>
    solicitar<RevisionDirectorOut>(`/api/expedientes/${id}/revision-director`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Director-Token": clave },
      body: JSON.stringify(cuerpo),
    }),
  urlStream: (id: number) => conToken(`/api/expedientes/${id}/stream`),

  // ------------------------------------------------------------------ v2 · flujo firma técnica → Vo.Bo.
  vistoBueno: (id: number, aprobado: boolean, observaciones: string) =>
    solicitar<{ estado: string; hash_bitacora: string; hash_firma_director: string }>(
      `/api/expedientes/${id}/visto-bueno`, json("POST", { aprobado, observaciones })),
  seleccionarInsumo: (id: number, codigo_insumo: string | null, justificacion: string) =>
    solicitar<{ codigo_insumo: string | null; hash_bitacora: string }>(
      `/api/expedientes/${id}/insumo`, json("PUT", { codigo_insumo, justificacion })),
  generarDocumento: (id: number, formato: "docx" | "pdf", tipo: "especificacion" | "dictamen" = "especificacion",
    oferta_id: number | null = null) =>
    descargar(`/api/expedientes/${id}/generar-documento`, { formato, tipo, oferta_id }),

  // ------------------------------------------------------------------ v2 · justificación técnica
  justificacion: (id: number) => solicitar<Justificacion>(`/api/expedientes/${id}/justificacion-tecnica`),
  editarJustificacion: (id: number, datos: { motivo_tecnico: string; categoria_motivo: string; requisitos_neutrales: RequisitoNeutral[] }) =>
    solicitar<Justificacion>(`/api/expedientes/${id}/justificacion-tecnica`, json("PUT", datos)),
  aprobarJustificacion: (id: number, observaciones: string) =>
    solicitar<Justificacion>(`/api/expedientes/${id}/justificacion-tecnica/aprobar`, json("POST", { observaciones })),

  // ------------------------------------------------------------------ v2 · catálogo de insumos
  insumos: (f: { q?: string; categoria?: string; incluir_bajas?: boolean } = {}) =>
    solicitar<Insumo[]>(`/api/insumos?${consulta(f)}`),
  crearInsumo: (datos: Omit<Insumo, "id" | "codigo_obligatorio">) => solicitar<Insumo>("/api/insumos", json("POST", datos)),
  editarInsumo: (id: number, datos: Partial<Insumo>) => solicitar<Insumo>(`/api/insumos/${id}`, json("PUT", datos)),
  bajaInsumo: (id: number) => solicitar<Insumo>(`/api/insumos/${id}`, { method: "DELETE" }),
  sugerenciasInsumo: (q: string, categoria = "") =>
    solicitar<{ sugerencias: SugerenciaInsumo[]; codigo_obligatorio: boolean | null }>(
      `/api/insumos/sugerencias?${consulta({ q, categoria })}`),

  // ------------------------------------------------------------------ v2 · base de conocimiento (RAG)
  documentosRag: (f: { tipo_documento?: string; q?: string } = {}) =>
    solicitar<DocumentoRAG[]>(`/api/rag/documentos?${consulta(f)}`),
  documentoRag: (id: number) => solicitar<DocumentoRAG>(`/api/rag/documentos/${id}`),
  fragmentosRag: (id: number) => solicitar<FragmentoRAG[]>(`/api/rag/documentos/${id}/fragmentos`),
  altaDocumentoRag: (datos: FormData) => solicitar<DocumentoRAG>("/api/rag/documentos", { method: "POST", body: datos }),
  cambioDocumentoRag: (id: number, datos: FormData) =>
    solicitar<DocumentoRAG>(`/api/rag/documentos/${id}`, { method: "PUT", body: datos }),
  reindexarDocumentoRag: (id: number) => solicitar<DocumentoRAG>(`/api/rag/documentos/${id}/reindexar`, { method: "POST" }),
  bajaDocumentoRag: (id: number, definitivo = false) =>
    solicitar<DocumentoRAG | null>(`/api/rag/documentos/${id}${definitivo ? "?definitivo=true" : ""}`, { method: "DELETE" }),

  // ------------------------------------------------------------------ v2 · usuarios y roles
  usuarios: () => solicitar<UsuarioAdmin[]>("/api/usuarios"),
  crearUsuario: (datos: { username: string; nombre_completo: string; email: string; password: string; rol: string }) =>
    solicitar<UsuarioAdmin>("/api/usuarios", json("POST", datos)),
  editarUsuario: (id: number, datos: Partial<{ nombre_completo: string; email: string; password: string; rol: string; activo: boolean }>) =>
    solicitar<UsuarioAdmin>(`/api/usuarios/${id}`, json("PUT", datos)),
  bajaUsuario: (id: number) => solicitar<UsuarioAdmin>(`/api/usuarios/${id}`, { method: "DELETE" }),
  roles: () => solicitar<RolAdmin[]>("/api/roles"),
  permisos: () => solicitar<{ codigo: string; descripcion: string; reservado: boolean }[]>("/api/roles/permisos"),
  crearRol: (datos: { codigo: string; nombre: string; descripcion: string; permisos: string[] }) =>
    solicitar<RolAdmin>("/api/roles", json("POST", datos)),
  editarRol: (id: number, datos: Partial<{ nombre: string; descripcion: string; permisos: string[] }>) =>
    solicitar<RolAdmin>(`/api/roles/${id}`, json("PUT", datos)),
  bajaRol: (id: number) => solicitar<null>(`/api/roles/${id}`, { method: "DELETE" }),
};

/** Permisos visuales: la API sigue siendo la autoridad (responde 403 si no corresponde). */
export function tienePermiso(...permisos: string[]): boolean {
  const propios = sesionActual()?.usuario.permisos ?? [];
  return permisos.some((p) => propios.includes(p));
}

export function rolActual(): string {
  return sesionActual()?.usuario.rol ?? "";
}
