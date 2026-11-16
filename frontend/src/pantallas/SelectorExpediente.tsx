import { useEffect, useState } from "react";
import { api, type ExpedienteResumen } from "../api";
import { claseCampo } from "../componentes/ui";

export function SelectorExpediente({ seleccionado, alSeleccionar }: {
  seleccionado: number | null;
  alSeleccionar: (id: number) => void;
}) {
  const [expedientes, setExpedientes] = useState<ExpedienteResumen[]>([]);

  useEffect(() => {
    api.listarExpedientes().then(setExpedientes).catch(() => setExpedientes([]));
  }, [seleccionado]);

  return (
    <label className="block w-full max-w-md">
      <span className="mb-1 block text-xs font-semibold tracking-wide text-slate-600 uppercase">Expediente</span>
      <select
        className={claseCampo}
        value={seleccionado ?? ""}
        onChange={(e) => e.target.value && alSeleccionar(Number(e.target.value))}
      >
        <option value="">Seleccione un expediente…</option>
        {expedientes.map((x) => (
          <option key={x.id} value={x.id}>
            {x.codigo_expediente} · {x.estado_display}
          </option>
        ))}
      </select>
    </label>
  );
}
