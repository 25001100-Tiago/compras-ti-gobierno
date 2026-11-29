import type { Calificacion, EstadoExpediente } from "./api";

export interface AgenteUI {
  rol: string;
  nombre: string;
}

export interface FaseUI {
  numero: 1 | 2 | 3 | 4;
  titulo: string;
  descripcion: string;
  agentes: AgenteUI[];
}

// Las 4 fases del monitor; coinciden con `fase_ui` de la API (backend/api/endpoints.py).
export const FASES: FaseUI[] = [
  {
    numero: 1,
    titulo: "Inicio / Clasificación",
    descripcion: "Recepción del expediente y clasificación en el área tecnológica",
    agentes: [
      { rol: "orquestador", nombre: "Recepción (Kafka)" },
      { rol: "agente_orquestador", nombre: "Agente Orquestador" },
      { rol: "agente_justificacion_tecnica", nombre: "Justificación Técnica (marcas)" },
    ],
  },
  {
    numero: 2,
    titulo: "Expertos de Dominio",
    descripcion: "Redacción técnica fundamentada en precedentes (RAG)",
    agentes: [
      { rol: "agente_experto_ciberseguridad", nombre: "Ciberseguridad" },
      { rol: "agente_experto_infraestructura_nube", nombre: "Infraestructura y nube" },
      { rol: "agente_experto_desarrollo_software", nombre: "Desarrollo de software" },
      { rol: "agente_experto_soporte_hardware", nombre: "Soporte y hardware" },
    ],
  },
  {
    numero: 3,
    titulo: "Cumplimiento Normativo",
    descripcion: "Insumos, anti-sesgo, evaluación de ofertas y Proxy DTI",
    agentes: [
      { rol: "agente_gestor_insumos", nombre: "Gestor de Insumos" },
      { rol: "agente_auditor_compras", nombre: "Auditor Anti-Sesgo" },
      { rol: "agente_evaluador_ofertas", nombre: "Evaluador de Ofertas" },
      { rol: "agente_revisor_final", nombre: "Revisor Final (Proxy DTI)" },
    ],
  },
  {
    numero: 4,
    titulo: "Documento Final",
    descripcion: "Firma técnica del analista y Visto Bueno del Director de TI",
    agentes: [
      { rol: "analista_ti", nombre: "Analista de TI (firma técnica)" },
      { rol: "director_ti", nombre: "Director de TI" },
      { rol: "salida_de_escape", nombre: "Salida de Escape" },
    ],
  },
];

export function nombreAgente(rol: string): string {
  for (const fase of FASES) {
    const agente = fase.agentes.find((a) => a.rol === rol);
    if (agente) return agente.nombre;
  }
  return rol;
}

export const ETIQUETA_CALIFICACION: Record<Calificacion, string> = {
  CUMPLE: "Cumple",
  SUPERA_VALIDO: "Supera - Válido",
  NO_CUMPLE: "No Cumple",
};

export const ESTILO_CALIFICACION: Record<Calificacion, string> = {
  CUMPLE: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  SUPERA_VALIDO: "bg-sky-50 text-sky-800 ring-sky-200",
  NO_CUMPLE: "bg-red-50 text-red-800 ring-red-200",
};

export const ESTILO_ESTADO: Record<EstadoExpediente, string> = {
  RECIBIDO: "bg-slate-100 text-slate-700 ring-slate-200",
  EN_PROCESO_AGENTES: "bg-blue-50 text-blue-800 ring-blue-200",
  PENDIENTE_REVISION_DIRECTOR: "bg-amber-50 text-amber-800 ring-amber-200",
  OBSERVADO_POR_DIRECTOR: "bg-orange-50 text-orange-800 ring-orange-200",
  APROBADO_Y_FIRMADO: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  ESCAPE_HUMANO: "bg-red-50 text-red-800 ring-red-200",
  pendiente_visto_bueno: "bg-amber-50 text-amber-800 ring-amber-200",
  aprobado: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  en_revision: "bg-orange-50 text-orange-800 ring-orange-200",
};

export const AREA: Record<string, string> = {
  ciberseguridad: "Ciberseguridad",
  infraestructura_nube: "Infraestructura y nube",
  desarrollo_software: "Desarrollo de software",
  soporte_hardware: "Soporte y hardware",
};

export const CATEGORIA: Record<string, string> = {
  equipo_computo: "Equipo de cómputo",
  accesorios: "Accesorios",
  software_licencias: "Software y licencias",
  desarrollo_servicios: "Desarrollo y servicios",
};

/** Regla condicional del código de insumo (CLAUDE.md, regla 5). */
export const codigoObligatorio = (categoria: string) => !["software_licencias", "desarrollo_servicios"].includes(categoria);

export const TIPO_DOCUMENTO_RAG: Record<string, string> = {
  normativa: "Normativa",
  plantilla_especificacion: "Plantilla de especificación",
  plantilla_dictamen: "Plantilla de dictamen",
  guia_tecnica: "Guía técnica",
};

export const ESTILO_INDEXACION: Record<string, string> = {
  indexado: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  pendiente: "bg-amber-50 text-amber-800 ring-amber-200",
  error: "bg-red-50 text-red-800 ring-red-200",
  purgado: "bg-slate-100 text-slate-600 ring-slate-200",
};

export const CATEGORIA_MOTIVO: Record<string, string> = {
  compatibilidad: "Compatibilidad / integración con la plataforma existente",
  continuidad_operativa: "Continuidad operativa",
  estandarizacion_seguridad: "Estandarización de seguridad",
  otro: "Otro motivo técnico",
};

export const fechaCorta = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("es-GT", { dateStyle: "short", timeStyle: "short" }) : "—";

export const hashCorto =(hash: string) => (hash ? `${hash.slice(0, 10)}…${hash.slice(-6)}` : "—");
