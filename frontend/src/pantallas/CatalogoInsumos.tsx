import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type Insumo } from "../api";
import { Alerta, Boton, Campo, Insignia, Tarjeta, claseCampo } from "../componentes/ui";
import { AREA, CATEGORIA, codigoObligatorio } from "../dominio";

type Borrador = Omit<Insumo, "id" | "codigo_obligatorio" | "atributos_obligatorios">;

const VACIO: Borrador = {
  codigo_insumo: "", nombre: "", renglon_presupuestario: "", area_tecnica: "soporte_hardware",
  categoria_compra: "equipo_computo", descripcion_tecnica: "", activo: true,
};

/** ABC de códigos de insumo (/api/insumos, roles admin y analista_ti). La baja es lógica. */
export function CatalogoInsumos() {
  const [insumos, setInsumos] = useState<Insumo[]>([]);
  const [q, setQ] = useState("");
  const [categoria, setCategoria] = useState("");
  const [bajas, setBajas] = useState(false);
  const [edicion, setEdicion] = useState<Insumo | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cargar = useCallback(() => {
    api.insumos({ q, categoria, incluir_bajas: bajas }).then(setInsumos).catch((e: Error) => setError(e.message));
  }, [q, categoria, bajas]);
  useEffect(() => {
    const t = setTimeout(cargar, 250);
    return () => clearTimeout(t);
  }, [cargar]);

  const desactivar = async (i: Insumo) => {
    if (!window.confirm(`¿Desactivar el código ${i.codigo_insumo}? Dejará de ofrecerse en búsquedas y sugerencias.`)) return;
    try {
      await api.bajaInsumo(i.id);
      cargar();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
      <div className="min-w-0 space-y-4">
        {error && <Alerta tono="error" titulo="Error">{error}</Alerta>}
        <Tarjeta titulo="Catálogo de insumos de TI">
          <div className="mb-4 flex flex-wrap gap-3">
            <input className={`${claseCampo} max-w-xs`} placeholder="Buscar código, nombre o descripción…" value={q}
              onChange={(e) => setQ(e.target.value)} aria-label="Buscar" />
            <select className={`${claseCampo} max-w-56`} value={categoria} onChange={(e) => setCategoria(e.target.value)} aria-label="Categoría">
              <option value="">Todas las categorías</option>
              {Object.entries(CATEGORIA).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={bajas} onChange={(e) => setBajas(e.target.checked)} /> Incluir desactivados
            </label>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3 font-medium">Código</th><th className="py-2 pr-3 font-medium">Nombre</th>
                  <th className="py-2 pr-3 font-medium">Renglón</th><th className="py-2 pr-3 font-medium">Categoría</th>
                  <th className="py-2 font-medium" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {insumos.map((i) => (
                  <tr key={i.id} className={`align-top ${i.activo ? "" : "opacity-50"}`}>
                    <td className="py-2 pr-3 font-mono font-semibold text-blue-900">{i.codigo_insumo}</td>
                    <td className="py-2 pr-3">
                      <span className="font-medium text-slate-900">{i.nombre}</span>
                      <span className="block text-xs text-slate-500">{AREA[i.area_tecnica]}</span>
                    </td>
                    <td className="py-2 pr-3">{i.renglon_presupuestario}</td>
                    <td className="py-2 pr-3">
                      <span className="block">{CATEGORIA[i.categoria_compra] ?? "—"}</span>
                      <Insignia className={i.codigo_obligatorio ? "bg-amber-50 text-amber-900 ring-amber-300" : "bg-sky-50 text-sky-800 ring-sky-200"}>
                        {i.codigo_obligatorio ? "Obligatorio" : "Opcional"}
                      </Insignia>
                    </td>
                    <td className="space-x-3 py-2 text-right text-xs whitespace-nowrap">
                      <button className="text-blue-900 underline" onClick={() => setEdicion(i)}>Editar</button>
                      {i.activo && <button className="text-orange-800 underline" onClick={() => desactivar(i)}>Desactivar</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {insumos.length === 0 && <p className="py-4 text-sm text-slate-500">Sin resultados.</p>}
          </div>
        </Tarjeta>
      </div>
      <FormularioInsumo key={edicion?.id ?? "nuevo"} insumo={edicion} alGuardar={() => { setEdicion(null); cargar(); }}
        alCancelar={() => setEdicion(null)} />
    </div>
  );
}

function FormularioInsumo({ insumo, alGuardar, alCancelar }: { insumo: Insumo | null; alGuardar: () => void; alCancelar: () => void }) {
  const [datos, setDatos] = useState<Borrador>(insumo ? { ...insumo } : VACIO);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const campo = <K extends keyof Borrador>(k: K) => (v: Borrador[K]) => setDatos({ ...datos, [k]: v });

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    setEnviando(true);
    setError(null);
    try {
      if (insumo) await api.editarInsumo(insumo.id, datos);
      else await api.crearInsumo({ ...datos, atributos_obligatorios: {} });
      alGuardar();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <form onSubmit={enviar}>
      <Tarjeta titulo={insumo ? `Editar ${insumo.codigo_insumo}` : "Nuevo código de insumo"}>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <Campo etiqueta="Código"><input required className={claseCampo} value={datos.codigo_insumo} onChange={(e) => campo("codigo_insumo")(e.target.value)} /></Campo>
            <Campo etiqueta="Renglón"><input required className={claseCampo} value={datos.renglon_presupuestario} onChange={(e) => campo("renglon_presupuestario")(e.target.value)} /></Campo>
          </div>
          <Campo etiqueta="Nombre"><input required className={claseCampo} value={datos.nombre} onChange={(e) => campo("nombre")(e.target.value)} /></Campo>
          <Campo etiqueta="Área técnica">
            <select className={claseCampo} value={datos.area_tecnica} onChange={(e) => campo("area_tecnica")(e.target.value)}>
              {Object.entries(AREA).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </Campo>
          <Campo etiqueta="Categoría de compra" ayuda={codigoObligatorio(datos.categoria_compra)
            ? "Equipo / accesorios: el código es obligatorio para firmar."
            : "Software / desarrollo: el código es opcional."}>
            <select className={claseCampo} value={datos.categoria_compra} onChange={(e) => campo("categoria_compra")(e.target.value)}>
              {Object.entries(CATEGORIA).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </Campo>
          <Campo etiqueta="Descripción técnica">
            <textarea required rows={4} className={claseCampo} value={datos.descripcion_tecnica} onChange={(e) => campo("descripcion_tecnica")(e.target.value)} />
          </Campo>
          {insumo && (
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={datos.activo} onChange={(e) => campo("activo")(e.target.checked)} /> Activo
            </label>
          )}
          <div className="flex gap-3">
            <Boton type="submit" disabled={enviando}>{insumo ? "Guardar cambios" : "Crear código"}</Boton>
            {insumo && <Boton type="button" variante="secundario" onClick={alCancelar}>Cancelar</Boton>}
          </div>
          {error && <Alerta tono="error" titulo="No se guardó">{error}</Alerta>}
        </div>
      </Tarjeta>
    </form>
  );
}
