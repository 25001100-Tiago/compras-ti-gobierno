import { useEffect, useState } from "react";
import { EVENTO_SESION_EXPIRADA, api, cerrarSesion, sesionActual } from "./api";
import { BandejaDirector } from "./pantallas/BandejaDirector";
import { InicioSesion } from "./pantallas/InicioSesion";
import { MonitorMultiagente } from "./pantallas/MonitorMultiagente";
import { NuevoProceso } from "./pantallas/NuevoProceso";

type Pantalla = "nuevo" | "monitor" | "bandeja";

const PANTALLAS: { id: Pantalla; numero: number; titulo: string }[] = [
  { id: "nuevo", numero: 1, titulo: "Nuevo proceso" },
  { id: "monitor", numero: 2, titulo: "Monitor multiagente" },
  { id: "bandeja", numero: 3, titulo: "Revisión y firma del Director" },
];

export default function App() {
  const [pantalla, setPantalla] = useState<Pantalla>("nuevo");
  const [expedienteId, setExpedienteId] = useState<number | null>(null);
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [sesion, setSesion] = useState(sesionActual);
  const [aviso, setAviso] = useState<string | null>(null);

  useEffect(() => {
    api.salud().then(() => setBackendOk(true)).catch(() => setBackendOk(false));
  }, []);

  useEffect(() => {
    const expirada = () => {
      setSesion(null);
      setAviso("Su sesión expiró o ya no es válida: ingrese de nuevo.");
    };
    window.addEventListener(EVENTO_SESION_EXPIRADA, expirada);
    return () => window.removeEventListener(EVENTO_SESION_EXPIRADA, expirada);
  }, []);

  const salir = () => {
    cerrarSesion();
    setSesion(null);
    setAviso(null);
  };

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      <header className="bg-blue-950 text-white">
        <div className="h-1 bg-gradient-to-r from-sky-400 via-white to-sky-400" />
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-6 py-4">
          <div>
            <p className="text-[11px] font-medium tracking-[0.2em] text-sky-200 uppercase">Gobierno de Guatemala · Dirección de Tecnologías de la Información</p>
            <h1 className="text-xl font-semibold">Compras TI — Especificaciones Técnicas y Dictámenes</h1>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-sky-100">
            {sesion && (
              <span>
                {sesion.usuario.nombre_completo} · <span className="font-semibold">{sesion.usuario.rol_nombre}</span>
                <button onClick={salir} className="ml-3 underline hover:text-white">Cerrar sesión</button>
              </span>
            )}
            <span className="flex items-center gap-2">
              <span className={`h-2 w-2 rounded-full ${backendOk ? "bg-emerald-400" : backendOk === false ? "bg-red-400" : "bg-slate-400"}`} />
              {backendOk ? "Sistema en línea" : backendOk === false ? "Backend no disponible" : "Verificando…"}
            </span>
          </div>
        </div>
        {sesion && <nav className="mx-auto flex max-w-7xl gap-1 px-6" aria-label="Pantallas">
          {PANTALLAS.map((p) => (
            <button
              key={p.id}
              onClick={() => setPantalla(p.id)}
              aria-current={pantalla === p.id ? "page" : undefined}
              className={`rounded-t-md px-4 py-2.5 text-sm font-medium transition ${
                pantalla === p.id ? "bg-slate-100 text-blue-950" : "text-sky-100 hover:bg-blue-900"
              }`}
            >
              <span className="mr-2 inline-flex h-5 w-5 items-center justify-center rounded-full bg-sky-400/20 text-xs">{p.numero}</span>
              {p.titulo}
            </button>
          ))}
        </nav>}
      </header>

      <main className="mx-auto max-w-7xl px-6 py-8">
        {!sesion && <InicioSesion aviso={aviso} alIniciar={() => { setSesion(sesionActual()); setAviso(null); }} />}
        {sesion && pantalla === "nuevo" && (
          <NuevoProceso
            alCrear={(id) => {
              setExpedienteId(id);
              setPantalla("monitor");
            }}
          />
        )}
        {sesion && pantalla === "monitor" && <MonitorMultiagente expedienteId={expedienteId} alSeleccionar={setExpedienteId} />}
        {sesion && pantalla === "bandeja" && <BandejaDirector expedienteInicial={expedienteId} />}
      </main>

      <footer className="mx-auto max-w-7xl px-6 pb-8 text-xs text-slate-500">
        Los agentes de IA producen borradores; todo documento oficial requiere revisión y firma del Director de TI.
        Cada paso queda registrado en una bitácora encadenada con SHA-256.
      </footer>
    </div>
  );
}
