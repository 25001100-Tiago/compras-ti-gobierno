import { useEffect, useState, type FormEvent } from "react";
import { api, tienePermiso, type ExpedienteResumen, type ProcesoCreado } from "../api";
import { Alerta, Boton, Campo, Tarjeta, claseCampo } from "../componentes/ui";

type Accion = "especificacion" | "dictamen";

const ACCIONES: { valor: Accion; titulo: string; detalle: string }[] = [
  {
    valor: "especificacion",
    titulo: "Generar Especificación Técnica",
    detalle: "A partir del oficio de solicitud de la unidad requirente. Los agentes redactan una especificación sin marcas y asignan el código de insumo.",
  },
  {
    valor: "dictamen",
    titulo: "Evaluar Oferta y Emitir Dictamen",
    detalle: "Sobre una especificación ya firmada. Los agentes evalúan requisito por requisito y emiten SÍ CUMPLE / NO CUMPLE con cita de página.",
  },
];

export function NuevoProceso({ alCrear }: { alCrear: (expedienteId: number) => void }) {
  // El solicitante solo carga oficios; las ofertas las procesa el analista de TI.
  const acciones = ACCIONES.filter((a) => a.valor === "especificacion" || tienePermiso("expedientes.procesar"));
  const [accion, setAccion] = useState<Accion>("especificacion");
  const [archivo, setArchivo] = useState<File | null>(null);
  const [texto, setTexto] = useState("");
  const [unidad, setUnidad] = useState("");
  const [aprobados, setAprobados] = useState<ExpedienteResumen[]>([]);
  const [expedienteId, setExpedienteId] = useState<string>("");
  const [proveedor, setProveedor] = useState("");
  const [nit, setNit] = useState("");
  const [monto, setMonto] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resultado, setResultado] = useState<ProcesoCreado | null>(null);

  useEffect(() => {
    if (accion !== "dictamen") return;
    api.listarExpedientes({ aprobados: true }).then(setAprobados).catch(() => setAprobados([]));
  }, [accion]);

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setResultado(null);
    if (!archivo && texto.trim().length < 20) {
      setError("Adjunte el documento (PDF, Word o TXT) o pegue el texto completo.");
      return;
    }
    const datos = new FormData();
    if (archivo) datos.append("archivo", archivo);
    setEnviando(true);
    try {
      let creado: ProcesoCreado;
      if (accion === "especificacion") {
        datos.append("unidad_requirente", unidad);
        datos.append("texto_oficio", texto);
        creado = await api.crearExpediente(datos);
      } else {
        datos.append("expediente_id", expedienteId);
        datos.append("nombre_proveedor", proveedor);
        datos.append("nit_proveedor", nit);
        datos.append("monto_ofertado_gtq", monto);
        datos.append("texto_oferta", texto);
        creado = await api.crearOferta(datos);
      }
      setResultado(creado);
      setTimeout(() => alCrear(creado.expediente_id), 900);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <form onSubmit={enviar} className="grid gap-6 lg:grid-cols-[1fr_22rem]">
      <div className="space-y-6">
        <Tarjeta titulo="1. Seleccione la acción">
          <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Acción">
            {acciones.map((a) => (
              <button
                type="button"
                role="radio"
                aria-checked={accion === a.valor}
                key={a.valor}
                onClick={() => setAccion(a.valor)}
                className={`rounded-lg border-2 p-4 text-left transition ${
                  accion === a.valor ? "border-blue-900 bg-blue-50/60" : "border-slate-200 hover:border-slate-300"
                }`}
              >
                <span className="block font-semibold text-slate-900">{a.titulo}</span>
                <span className="mt-1 block text-sm text-slate-600">{a.detalle}</span>
              </button>
            ))}
          </div>
        </Tarjeta>

        <Tarjeta titulo={accion === "especificacion" ? "2. Oficio de solicitud" : "2. Oferta del proveedor"}>
          <div className="space-y-4">
            <label
              className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-8 text-center transition ${
                archivo ? "border-blue-900 bg-blue-50/40" : "border-slate-300 hover:border-blue-800"
              }`}
            >
              <span className="text-sm font-semibold text-slate-800">
                {archivo ? archivo.name : "Haga clic para adjuntar el documento"}
              </span>
              <span className="mt-1 text-xs text-slate-500">
                {archivo ? `${(archivo.size / 1024).toFixed(0)} KB` : "PDF, Word (.docx) o texto (.txt) — máx. 20 MB"}
              </span>
              <input
                type="file"
                accept=".pdf,.docx,.txt,.md"
                className="sr-only"
                onChange={(e) => setArchivo(e.target.files?.[0] ?? null)}
              />
            </label>
            {archivo && (
              <button type="button" className="text-xs text-slate-600 underline" onClick={() => setArchivo(null)}>
                Quitar archivo
              </button>
            )}
            {!archivo && (
              <Campo etiqueta="…o pegue el texto" ayuda="Se usa solo si no adjunta un archivo.">
                <textarea rows={7} className={claseCampo} value={texto} onChange={(e) => setTexto(e.target.value)} />
              </Campo>
            )}
          </div>
        </Tarjeta>
      </div>

      <div className="space-y-6">
        <Tarjeta titulo="3. Datos del proceso">
          <div className="space-y-4">
            {accion === "especificacion" ? (
              <Campo etiqueta="Unidad requirente">
                <input required className={claseCampo} value={unidad} onChange={(e) => setUnidad(e.target.value)}
                  placeholder="p. ej. Unidad de Redes" />
              </Campo>
            ) : (
              <>
                <Campo etiqueta="Especificación aprobada" ayuda="Solo expedientes con Firma Técnica y Visto Bueno del Director de TI.">
                  <select required className={claseCampo} value={expedienteId} onChange={(e) => setExpedienteId(e.target.value)}>
                    <option value="">Seleccione…</option>
                    {aprobados.map((x) => (
                      <option key={x.id} value={x.id}>
                        {x.codigo_expediente} — {x.titulo || x.unidad_requirente}
                      </option>
                    ))}
                  </select>
                </Campo>
                <Campo etiqueta="Proveedor">
                  <input required className={claseCampo} value={proveedor} onChange={(e) => setProveedor(e.target.value)} />
                </Campo>
                <div className="grid grid-cols-2 gap-3">
                  <Campo etiqueta="NIT">
                    <input required className={claseCampo} value={nit} onChange={(e) => setNit(e.target.value)} />
                  </Campo>
                  <Campo etiqueta="Monto (Q)">
                    <input required type="number" min="0" step="0.01" className={claseCampo} value={monto}
                      onChange={(e) => setMonto(e.target.value)} />
                  </Campo>
                </div>
                {aprobados.length === 0 && (
                  <Alerta tono="aviso" titulo="No hay especificaciones firmadas">
                    Primero genere y firme una Especificación Técnica.
                  </Alerta>
                )}
              </>
            )}
            <Boton type="submit" className="w-full" disabled={enviando}>
              {enviando ? "Enviando…" : "Iniciar flujo multiagente"}
            </Boton>
          </div>
        </Tarjeta>
        {error && <Alerta tono="error" titulo="No se pudo iniciar el proceso">{error}</Alerta>}
        {resultado && (
          <Alerta tono={resultado.evento_publicado ? "exito" : "aviso"} titulo={`Expediente ${resultado.codigo_expediente}`}>
            {resultado.evento_publicado
              ? `Documento recibido (${resultado.caracteres_extraidos.toLocaleString("es-GT")} caracteres). Abriendo el monitor…`
              : "Expediente registrado, pero el bus de eventos no respondió: los agentes no iniciaron."}
          </Alerta>
        )}
        <p className="text-xs leading-relaxed text-slate-500">
          Los agentes solo producen borradores. Ningún documento es oficial hasta que el Director de TI lo revise y firme.
        </p>
      </div>
    </form>
  );
}
