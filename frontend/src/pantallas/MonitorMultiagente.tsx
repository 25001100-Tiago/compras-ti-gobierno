import { Fragment } from "react";
import type { ExpedienteResumen, Paso } from "../api";
import { Alerta, InsigniaEstado, Tarjeta } from "../componentes/ui";
import { AREA, FASES, type FaseUI, hashCorto, nombreAgente } from "../dominio";
import { useStreamExpediente } from "../useStreamExpediente";
import { SelectorExpediente } from "./SelectorExpediente";

type EstadoNodo = "pendiente" | "activo" | "completado" | "escape" | "espera_humana" | "firmado";

const ESTILO_NODO: Record<EstadoNodo, string> = {
  pendiente: "border-slate-200 bg-slate-50 text-slate-400",
  activo: "border-blue-700 bg-blue-50 text-blue-900 shadow-[0_0_0_4px_rgba(29,78,216,0.15)] animate-pulse",
  completado: "border-emerald-600 bg-emerald-50 text-emerald-900",
  escape: "border-red-600 bg-red-50 text-red-900",
  espera_humana: "border-amber-500 bg-amber-50 text-amber-900",
  firmado: "border-emerald-700 bg-emerald-100 text-emerald-950",
};

const ETIQUETA_NODO: Record<EstadoNodo, string> = {
  pendiente: "En espera",
  activo: "Procesando",
  completado: "Completado",
  escape: "Salida de escape",
  espera_humana: "Espera firma",
  firmado: "Firmado",
};

function estadoFase(fase: FaseUI, pasos: Paso[], estado: ExpedienteResumen | null): EstadoNodo {
  const propios = pasos.filter((p) => p.fase_ui === fase.numero);
  const ultimo = pasos[pasos.length - 1];
  const enProceso = estado?.estado === "EN_PROCESO_AGENTES" || estado?.estado === "RECIBIDO";
  if (propios.some((p) => p.agente_rol === "salida_de_escape" || p.salida_de_escape)) return "escape";
  if (fase.numero === 4) {
    if (estado?.estado === "ESCAPE_HUMANO") return "escape";
    if ((estado?.estado === "APROBADO_Y_FIRMADO" || estado?.estado === "aprobado") && propios.length) return "firmado";
    if (["PENDIENTE_REVISION_DIRECTOR", "pendiente_visto_bueno", "en_revision"].includes(estado?.estado ?? "")
        || (estado?.ofertas_pendientes_director ?? 0) > 0)
      return "espera_humana";
    return propios.length ? "completado" : "pendiente";
  }
  if (!propios.length) return "pendiente";
  if (enProceso && ultimo?.fase_ui === fase.numero) return "activo";
  return "completado";
}

function estadoAgente(rol: string, pasos: Paso[], estado: ExpedienteResumen | null): EstadoNodo {
  const propios = pasos.filter((p) => p.agente_rol === rol);
  if (!propios.length) return "pendiente";
  if (propios.some((p) => p.salida_de_escape) || rol === "salida_de_escape") return "escape";
  const ultimo = pasos[pasos.length - 1];
  if (estado?.estado === "EN_PROCESO_AGENTES" && ultimo?.agente_rol === rol) return "activo";
  return "completado";
}

export function MonitorMultiagente({ expedienteId, alSeleccionar }: {
  expedienteId: number | null;
  alSeleccionar: (id: number) => void;
}) {
  const { pasos, estado, conexion } = useStreamExpediente(expedienteId);
  const tokens = pasos.reduce((s, p) => s + p.tokens_entrada + p.tokens_salida, 0);
  const escape = pasos.find((p) => p.salida_de_escape);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <SelectorExpediente seleccionado={expedienteId} alSeleccionar={alSeleccionar} />
        {estado && (
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <InsigniaEstado estado={estado.estado} texto={estado.estado_display} />
            {estado.area_tecnica && <span className="text-slate-600">Área: {AREA[estado.area_tecnica] ?? estado.area_tecnica}</span>}
            <span className="flex items-center gap-1.5 text-slate-600">
              <span className={`h-2 w-2 rounded-full ${conexion === "en_vivo" ? "bg-emerald-500" : "bg-amber-500 animate-pulse"}`} />
              {conexion === "en_vivo" ? "En vivo" : conexion === "conectando" ? "Conectando…" : "Reconectando…"}
            </span>
          </div>
        )}
      </div>

      {expedienteId == null ? (
        <Alerta tono="info" titulo="Seleccione un expediente">Elija un expediente para seguir el trabajo de los agentes en tiempo real.</Alerta>
      ) : (
        <>
          {escape && (
            <Alerta tono="error" titulo={`Salida de Escape activada por ${nombreAgente(escape.agente_rol)}`}>
              {escape.motivo_escape ?? estado?.motivo_salida_escape} — El caso requiere decisión humana.
            </Alerta>
          )}

          <Tarjeta titulo="Flujo multiagente">
            <ol className="grid items-stretch gap-3 lg:grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr]">
              {FASES.map((fase, i) => {
                const nodo = estadoFase(fase, pasos, estado);
                return (
                  <Fragment key={fase.numero}>
                    <li className={`rounded-lg border-2 p-4 transition-all duration-500 ${ESTILO_NODO[nodo]}`}>
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-xs font-bold tracking-widest uppercase">Fase {fase.numero}</span>
                        <span className="text-[11px] font-medium">{ETIQUETA_NODO[nodo]}</span>
                      </div>
                      <p className="mt-1 font-semibold text-slate-900">{fase.titulo}</p>
                      <p className="mb-3 text-xs text-slate-600">{fase.descripcion}</p>
                      <ul className="space-y-1.5">
                        {fase.agentes.map((a) => {
                          const ea = estadoAgente(a.rol, pasos, estado);
                          const veces = pasos.filter((p) => p.agente_rol === a.rol).length;
                          return (
                            <li key={a.rol} className="flex items-center gap-2 text-xs text-slate-800">
                              <span
                                className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                                  { pendiente: "bg-slate-300", activo: "bg-blue-600 animate-pulse", completado: "bg-emerald-600",
                                    escape: "bg-red-600", espera_humana: "bg-amber-500", firmado: "bg-emerald-700" }[ea]
                                }`}
                              />
                              <span className={ea === "pendiente" ? "text-slate-400" : ""}>{a.nombre}</span>
                              {veces > 1 && <span className="ml-auto rounded bg-white/70 px-1.5 text-[10px] text-slate-600">×{veces}</span>}
                            </li>
                          );
                        })}
                      </ul>
                    </li>
                    {i < FASES.length - 1 && (
                      <li aria-hidden className="hidden items-center justify-center text-2xl text-slate-300 lg:flex">→</li>
                    )}
                  </Fragment>
                );
              })}
            </ol>
          </Tarjeta>

          <Tarjeta
            titulo="Actividad de los agentes"
            acciones={<span className="text-xs text-slate-500">{pasos.length} pasos · {tokens.toLocaleString("es-GT")} tokens</span>}
          >
            {pasos.length === 0 ? (
              <p className="text-sm text-slate-500">Esperando el primer evento del bus de agentes…</p>
            ) : (
              <ol className="relative space-y-3 border-l-2 border-slate-200 pl-5">
                {[...pasos].reverse().map((p) => (
                  <li key={p.paso_numero} className="relative">
                    <span className={`absolute top-1.5 -left-[27px] h-3 w-3 rounded-full ring-4 ring-white ${
                      p.salida_de_escape ? "bg-red-600" : p.agente_rol === "director_ti" ? "bg-amber-500" : "bg-blue-800"}`} />
                    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                      <span className="text-sm font-semibold text-slate-900">#{p.paso_numero} {nombreAgente(p.agente_rol)}</span>
                      <span className="text-xs text-slate-500">{p.fase.replace(/_/g, " ")}</span>
                      <span className="text-xs text-slate-500">{p.modelo_llm}</span>
                      <span className="text-xs text-slate-500">{p.latencia_ms} ms</span>
                      <span className="text-xs text-slate-500">{p.tokens_entrada + p.tokens_salida} tokens</span>
                      <code className="ml-auto text-[11px] text-slate-500" title={p.hash_actual}>{hashCorto(p.hash_actual)}</code>
                    </div>
                    {p.motivo_escape && <p className="mt-1 text-xs text-red-700">{p.motivo_escape}</p>}
                  </li>
                ))}
              </ol>
            )}
          </Tarjeta>
        </>
      )}
    </div>
  );
}
