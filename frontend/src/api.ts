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

async function solicitar<T>(url: string, init?: RequestInit): Promise<T> {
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
  return (await respuesta.json()) as T;
}

export const api = {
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
};
