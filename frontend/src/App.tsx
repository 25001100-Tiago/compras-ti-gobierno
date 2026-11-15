import { useEffect, useState } from "react";

type Health = {
  status: string;
  base_datos: string;
  insumos: number;
  precedentes: number;
};

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(setHealth)
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <main className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white px-6 py-4">
        <h1 className="text-xl font-semibold">Compras TI — Especificaciones y Dictámenes</h1>
        <p className="text-sm text-slate-600">Departamento de Tecnologías de la Información</p>
      </header>
      <section className="mx-auto max-w-3xl p-6">
        <h2 className="mb-3 text-lg font-medium">Estado del sistema</h2>
        {error && <p className="rounded bg-red-50 p-3 text-red-700">Backend no disponible: {error}</p>}
        {!error && !health && <p className="text-slate-500">Consultando…</p>}
        {health && (
          <dl className="grid grid-cols-3 gap-4">
            <div className="rounded border bg-white p-4">
              <dt className="text-sm text-slate-500">Estado</dt>
              <dd className="text-2xl font-semibold">{health.status}</dd>
            </div>
            <div className="rounded border bg-white p-4">
              <dt className="text-sm text-slate-500">Insumos</dt>
              <dd className="text-2xl font-semibold">{health.insumos}</dd>
            </div>
            <div className="rounded border bg-white p-4">
              <dt className="text-sm text-slate-500">Precedentes RAG</dt>
              <dd className="text-2xl font-semibold">{health.precedentes}</dd>
            </div>
          </dl>
        )}
      </section>
    </main>
  );
}
