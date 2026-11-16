// Cliente tipado de la API Django Ninja (/api). En desarrollo, Vite hace proxy de /api al backend.

export type Calificacion = "CUMPLE" | "SUPERA_VALIDO" | "NO_CUMPLE";
export type Dictamen = "PENDIENTE" | "SI_CUMPLE" | "NO_CUMPLE";
export type EstadoExpediente =
  | "RECIBIDO"
  | "EN_PROCESO_AGENTES"
  | "PENDIENTE_REVISION_DIRECTOR"
  | "OBSERVADO_POR_DIRECTOR"
  | "APROBADO_Y_FIRMADO"
  | "ESCAPE_HUMANO";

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
  const respuesta = await fetch(url, init);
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
  urlStream: (id: number) => `/api/expedientes/${id}/stream`,
};
