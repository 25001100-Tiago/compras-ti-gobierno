import { useEffect, useMemo, useState } from "react";
import { EVENTO_SESION_EXPIRADA, api, cerrarSesion, sesionActual, tienePermiso } from "./api";
import { BaseConocimiento } from "./pantallas/BaseConocimiento";
import { CatalogoInsumos } from "./pantallas/CatalogoInsumos";
import { Expedientes } from "./pantallas/Expedientes";
import { InicioSesion } from "./pantallas/InicioSesion";
import { MonitorMultiagente } from "./pantallas/MonitorMultiagente";
import { NuevoProceso } from "./pantallas/NuevoProceso";
import { UsuariosRoles } from "./pantallas/UsuariosRoles";

type Pantalla = "nuevo" | "monitor" | "expedientes" | "rag" | "insumos" | "usuarios";

/** Navegación visual por permisos del rol (la API sigue validando cada acción). */
const PANTALLAS: { id: Pantalla; titulo: string; permisos: string[] }[] = [
  { id: "nuevo", titulo: "Nuevo proceso", permisos: ["expedientes.crear"] },
  { id: "monitor", titulo: "Monitor multiagente", permisos: ["expedientes.ver_todos", "expedientes.ver_propios"] },
  { id: "expedientes", titulo: "Expedientes y firmas", permisos: ["expedientes.ver_todos", "expedientes.ver_propios"] },
  { id: "rag", titulo: "Base de conocimiento", permisos: ["rag.gestionar"] },
  { id: "insumos", titulo: "Catálogo de insumos", permisos: ["insumos.gestionar"] },
  { id: "usuarios", titulo: "Usuarios y roles", permisos: ["usuarios.gestionar", "roles.gestionar"] },
];

export default function App() {
  const [sesion, setSesion] = useState(sesionActual);
  const visibles = useMemo(() => (sesion ? PANTALLAS.filter((p) => tienePermiso(...p.permisos)) : []), [sesion]);
  const [pantalla, setPantalla] = useState<Pantalla | null>(null);
  const [expedienteId, setExpedienteId] = useState<number | null>(null);
  const [backendOk, setBackendOk] = useState<boolean | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);
  const actual = visibles.find((p) => p.id === pantalla)?.id ?? visibles[0]?.id ?? null;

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
    setPantalla(null);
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
                <code className="ml-1 rounded bg-blue-900 px-1.5 py-0.5 text-[10px]">{sesion.usuario.rol}</code>
                <button onClick={salir} className="ml-3 underline hover:text-white">Cerrar sesión</button>
              </span>
            )}
            <span className="flex items-center gap-2">
              <span className={`h-2 w-2 rounded-full ${backendOk ? "bg-emerald-400" : backendOk === false ? "bg-red-400" : "bg-slate-400"}`} />
              {backendOk ? "Sistema en línea" : backendOk === false ? "Backend no disponible" : "Verificando…"}
            </span>
          </div>
        </div>
        {sesion && (
          <nav className="mx-auto flex max-w-7xl flex-wrap gap-1 px-6" aria-label="Pantallas">
            {visibles.map((p) => (
              <button key={p.id} onClick={() => setPantalla(p.id)} aria-current={actual === p.id ? "page" : undefined}
                className={`rounded-t-md px-4 py-2.5 text-sm font-medium transition ${
                  actual === p.id ? "bg-slate-100 text-blue-950" : "text-sky-100 hover:bg-blue-900"}`}>
                {p.titulo}
              </button>
            ))}
          </nav>
        )}
      </header>

      <main className="mx-auto max-w-7xl px-6 py-8">
        {!sesion && <InicioSesion aviso={aviso} alIniciar={() => { setSesion(sesionActual()); setAviso(null); }} />}
        {sesion && actual === null && (
          <p className="text-sm text-slate-600">Su rol no tiene pantallas asignadas. Contacte al administrador.</p>
        )}
        {sesion && actual === "nuevo" && (
          <NuevoProceso alCrear={(id) => { setExpedienteId(id); setPantalla("monitor"); }} />
        )}
        {sesion && actual === "monitor" && <MonitorMultiagente expedienteId={expedienteId} alSeleccionar={setExpedienteId} />}
        {sesion && actual === "expedientes" && <Expedientes expedienteInicial={expedienteId} />}
        {sesion && actual === "rag" && <BaseConocimiento />}
        {sesion && actual === "insumos" && <CatalogoInsumos />}
        {sesion && actual === "usuarios" && <UsuariosRoles />}
      </main>

      <footer className="mx-auto max-w-7xl px-6 pb-8 text-xs text-slate-500">
        Los agentes de IA producen borradores; todo documento oficial requiere la Firma Técnica del analista de TI y el
        Visto Bueno del Director de TI. Cada paso queda registrado en una bitácora encadenada con SHA-256.
      </footer>
    </div>
  );
}
