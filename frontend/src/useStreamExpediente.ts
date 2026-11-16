import { useEffect, useState } from "react";
import { api, type ExpedienteResumen, type Paso } from "./api";

export type Conexion = "conectando" | "en_vivo" | "reconectando";

/** Suscripción SSE a /api/expedientes/{id}/stream (EventSource reconecta solo con Last-Event-ID). */
export function useStreamExpediente(expedienteId: number | null) {
  const [pasos, setPasos] = useState<Paso[]>([]);
  const [estado, setEstado] = useState<ExpedienteResumen | null>(null);
  const [conexion, setConexion] = useState<Conexion>("conectando");

  useEffect(() => {
    setPasos([]);
    setEstado(null);
    if (expedienteId == null) return;
    setConexion("conectando");
    const fuente = new EventSource(api.urlStream(expedienteId));
    fuente.addEventListener("open", () => setConexion("en_vivo"));
    fuente.addEventListener("error", () => setConexion("reconectando"));
    fuente.addEventListener("paso", (e) => {
      const paso = JSON.parse((e as MessageEvent<string>).data) as Paso;
      setPasos((previos) => (previos.some((p) => p.paso_numero === paso.paso_numero) ? previos : [...previos, paso]));
    });
    fuente.addEventListener("estado", (e) => setEstado(JSON.parse((e as MessageEvent<string>).data) as ExpedienteResumen));
    return () => fuente.close();
  }, [expedienteId]);

  return { pasos, estado, conexion };
}
