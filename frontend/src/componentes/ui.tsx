import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { EstadoExpediente } from "../api";
import { ESTILO_ESTADO } from "../dominio";

export function Tarjeta({ titulo, acciones, children, className = "" }: {
  titulo?: ReactNode;
  acciones?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-lg border border-slate-200 bg-white shadow-sm ${className}`}>
      {titulo && (
        <header className="flex items-center justify-between gap-3 border-b border-slate-100 px-5 py-3">
          <h3 className="text-sm font-semibold tracking-wide text-slate-800 uppercase">{titulo}</h3>
          {acciones}
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Insignia({ children, className }: { children: ReactNode; className: string }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${className}`}>
      {children}
    </span>
  );
}

export function InsigniaEstado({ estado, texto }: { estado: EstadoExpediente; texto: string }) {
  return <Insignia className={ESTILO_ESTADO[estado]}>{texto}</Insignia>;
}

export function Alerta({ tono, titulo, children }: { tono: "error" | "aviso" | "exito" | "info"; titulo: string; children?: ReactNode }) {
  const estilos = {
    error: "border-red-300 bg-red-50 text-red-900",
    aviso: "border-amber-300 bg-amber-50 text-amber-900",
    exito: "border-emerald-300 bg-emerald-50 text-emerald-900",
    info: "border-blue-200 bg-blue-50 text-blue-900",
  }[tono];
  return (
    <div role={tono === "error" ? "alert" : "status"} className={`rounded-md border-l-4 px-4 py-3 text-sm ${estilos}`}>
      <p className="font-semibold">{titulo}</p>
      {children && <div className="mt-1">{children}</div>}
    </div>
  );
}

export function Boton({ variante = "primario", className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
  variante?: "primario" | "secundario" | "peligro";
}) {
  const estilos = {
    primario: "bg-blue-900 text-white hover:bg-blue-800 focus-visible:outline-blue-900",
    secundario: "bg-white text-slate-800 ring-1 ring-slate-300 hover:bg-slate-50 focus-visible:outline-slate-500",
    peligro: "bg-white text-orange-800 ring-1 ring-orange-300 hover:bg-orange-50 focus-visible:outline-orange-600",
  }[variante];
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 rounded-md px-4 py-2 text-sm font-semibold shadow-sm transition focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-50 ${estilos} ${className}`}
    />
  );
}

export const claseCampo =
  "block w-full rounded-md border-0 px-3 py-2 text-sm text-slate-900 ring-1 ring-slate-300 ring-inset placeholder:text-slate-400 focus:ring-2 focus:ring-blue-800";

export function Campo({ etiqueta, ayuda, children }: { etiqueta: string; ayuda?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-slate-700">{etiqueta}</span>
      {children}
      {ayuda && <span className="mt-1 block text-xs text-slate-500">{ayuda}</span>}
    </label>
  );
}
