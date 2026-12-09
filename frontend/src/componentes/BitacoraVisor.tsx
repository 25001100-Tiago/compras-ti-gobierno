import { useState } from "react";
import { api, rolActual, type Bitacora } from "../api";
import { nombreAgente } from "../dominio";
import { Insignia, Tarjeta } from "./ui";

const claseExportar =
  "rounded-md bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-slate-700 disabled:opacity-50";

export function BitacoraVisor({ bitacora }: { bitacora: Bitacora | null }) {
  const [exportando, setExportando] = useState(false);
  const [aviso, setAviso] = useState("");
  // La exportación de la cadena SHA-256 es exclusiva de auditoría (la API responde 403 a los demás roles).
  const puedeExportar = ["auditor", "admin"].includes(rolActual());

  async function exportar(formato: "json" | "txt") {
    if (!bitacora) return;
    setExportando(true);
    setAviso("");
    try {
      setAviso(`Descargado: ${await api.exportarBitacora(bitacora.expediente_id, formato)}`);
    } catch (e) {
      setAviso(`No se pudo exportar: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setExportando(false);
    }
  }

  return (
    <Tarjeta
      titulo="Bitácora de gobernanza (SHA-256)"
      acciones={
        bitacora && (
          <div className="flex flex-wrap items-center gap-2">
            {puedeExportar && (
              <>
                <button type="button" className={claseExportar} disabled={exportando} onClick={() => exportar("json")}>
                  {exportando ? "Exportando…" : "Exportar Bitácora"}
                </button>
                <button type="button" className="text-xs font-medium text-slate-600 underline hover:text-slate-900" disabled={exportando} onClick={() => exportar("txt")}>
                  .txt
                </button>
              </>
            )}
            <Insignia className={bitacora.integridad_bitacora ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-red-50 text-red-800 ring-red-200"}>
              {bitacora.integridad_bitacora ? "✓ Cadena íntegra" : "✗ Cadena alterada"}
            </Insignia>
          </div>
        )
      }
    >
      {aviso && <p className="mb-2 text-xs text-slate-600">{aviso}</p>}
      {!bitacora ? (
        <p className="text-sm text-slate-500">Cargando bitácora…</p>
      ) : (
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-white text-slate-500">
              <tr>
                <th className="py-2 pr-3 font-medium">#</th>
                <th className="py-2 pr-3 font-medium">Agente</th>
                <th className="py-2 pr-3 font-medium">Modelo</th>
                <th className="py-2 pr-3 font-medium">Tokens</th>
                <th className="py-2 pr-3 font-medium">Hash previo → Hash actual</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {bitacora.pasos.map((p) => (
                <tr key={p.paso_numero} className={p.salida_de_escape ? "bg-red-50/60" : ""}>
                  <td className="py-2 pr-3 align-top text-slate-500">{p.paso_numero}</td>
                  <td className="py-2 pr-3 align-top">
                    <span className="font-medium text-slate-900">{nombreAgente(p.agente_rol)}</span>
                    <span className="block text-slate-500">{p.fase.replace(/_/g, " ")}</span>
                  </td>
                  <td className="py-2 pr-3 align-top text-slate-600">{p.modelo_llm}</td>
                  <td className="py-2 pr-3 align-top text-slate-600">{p.tokens_entrada + p.tokens_salida}</td>
                  <td className="py-2 pr-3 align-top font-mono text-[11px] break-all text-slate-600">
                    <span className="text-slate-400">{p.hash_previo.slice(0, 16)}… →</span>
                    <br />
                    <span className="text-slate-900">{p.hash_actual}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Tarjeta>
  );
}
