import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type DocumentoRAG, type FragmentoRAG } from "../api";
import { Alerta, Boton, Campo, Insignia, Tarjeta, claseCampo } from "../componentes/ui";
import { AREA, ESTILO_INDEXACION, TIPO_DOCUMENTO_RAG, fechaCorta } from "../dominio";

/** ABC de la base de conocimiento RAG (/api/rag/documentos, rol admin): normativa, plantillas y guías. */
export function BaseConocimiento() {
  const [documentos, setDocumentos] = useState<DocumentoRAG[]>([]);
  const [filtroTipo, setFiltroTipo] = useState("");
  const [seleccion, setSeleccion] = useState<DocumentoRAG | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cargar = useCallback(() => {
    api.documentosRag({ tipo_documento: filtroTipo }).then(setDocumentos).catch((e: Error) => setError(e.message));
  }, [filtroTipo]);
  useEffect(cargar, [cargar]);

  const refrescar = (doc?: DocumentoRAG | null) => {
    cargar();
    setSeleccion(doc ?? null);
  };

  return (
    <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
      <div className="min-w-0 space-y-6">
        {error && <Alerta tono="error" titulo="Error">{error}</Alerta>}
        <Tarjeta titulo="Base de conocimiento (RAG)" acciones={
          <select className="rounded-md border-0 py-1 text-xs ring-1 ring-slate-300" value={filtroTipo} onChange={(e) => setFiltroTipo(e.target.value)}
            aria-label="Filtrar por tipo">
            <option value="">Todos los tipos</option>
            {Object.entries(TIPO_DOCUMENTO_RAG).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          </select>
        }>
          {documentos.length === 0 ? <p className="text-sm text-slate-500">No hay documentos.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-slate-500">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Título</th><th className="py-2 pr-3 font-medium">Tipo</th>
                    <th className="py-2 pr-3 font-medium">Versión</th><th className="py-2 pr-3 font-medium">Indexación</th>
                    <th className="py-2 pr-3 font-medium">Fragmentos</th><th className="py-2 font-medium">Carga</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {documentos.map((d) => (
                    <tr key={d.id} onClick={() => setSeleccion(d)}
                      className={`cursor-pointer align-top ${seleccion?.id === d.id ? "bg-blue-50" : "hover:bg-slate-50"} ${d.activo ? "" : "opacity-60"}`}>
                      <td className="py-2 pr-3">
                        <span className="font-medium text-slate-900">{d.titulo}</span>
                        {d.metadatos?.plantilla_institucional === true && (
                          <Insignia className="ml-2 bg-blue-50 text-blue-800 ring-blue-200">Plantilla institucional</Insignia>
                        )}
                        <span className="block text-xs text-slate-500">{d.nombre_archivo || "texto Markdown"}{d.area_tecnica && ` · ${AREA[d.area_tecnica]}`}</span>
                      </td>
                      <td className="py-2 pr-3 text-slate-700">{TIPO_DOCUMENTO_RAG[d.tipo_documento] ?? d.tipo_documento}</td>
                      <td className="py-2 pr-3 text-slate-700">{d.version}</td>
                      <td className="py-2 pr-3"><Insignia className={ESTILO_INDEXACION[d.estado_indexacion] ?? ""}>{d.activo ? d.estado_indexacion : "baja"}</Insignia></td>
                      <td className="py-2 pr-3 text-slate-700">{d.total_fragmentos}</td>
                      <td className="py-2 text-xs text-slate-500">{fechaCorta(d.fecha_carga)}<br />{d.creado_por?.username ?? "semilla"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Tarjeta>
        {seleccion && <DetalleDocumento key={seleccion.id} documento={seleccion} alCambiar={refrescar} />}
      </div>
      <FormularioAlta alCrear={refrescar} />
    </div>
  );
}

function FormularioAlta({ alCrear }: { alCrear: (d: DocumentoRAG) => void }) {
  const [titulo, setTitulo] = useState("");
  const [tipo, setTipo] = useState("plantilla_especificacion");
  const [version, setVersion] = useState("1.0");
  const [area, setArea] = useState("");
  const [institucional, setInstitucional] = useState(true);
  const [archivo, setArchivo] = useState<File | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    if (!archivo) return setError("Adjunte un archivo PDF, DOCX o Markdown.");
    const datos = new FormData();
    datos.append("titulo", titulo);
    datos.append("tipo_documento", tipo);
    datos.append("version", version);
    datos.append("area_tecnica", area);
    datos.append("metadatos", JSON.stringify(tipo.startsWith("plantilla_") ? { plantilla_institucional: institucional } : {}));
    datos.append("archivo", archivo);
    setEnviando(true);
    setError(null);
    try {
      alCrear(await api.altaDocumentoRag(datos));
      setTitulo("");
      setArchivo(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <form onSubmit={enviar}>
      <Tarjeta titulo="Subir documento">
        <div className="space-y-3">
          <Campo etiqueta="Título"><input required minLength={5} className={claseCampo} value={titulo} onChange={(e) => setTitulo(e.target.value)} /></Campo>
          <Campo etiqueta="Tipo de documento">
            <select className={claseCampo} value={tipo} onChange={(e) => setTipo(e.target.value)}>
              {Object.entries(TIPO_DOCUMENTO_RAG).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </Campo>
          <div className="grid grid-cols-2 gap-3">
            <Campo etiqueta="Versión"><input className={claseCampo} value={version} onChange={(e) => setVersion(e.target.value)} /></Campo>
            <Campo etiqueta="Área técnica">
              <select className={claseCampo} value={area} onChange={(e) => setArea(e.target.value)}>
                <option value="">General</option>
                {Object.entries(AREA).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </Campo>
          </div>
          {tipo.startsWith("plantilla_") && (
            <label className="flex items-start gap-2 text-sm text-slate-700">
              <input type="checkbox" className="mt-1" checked={institucional} onChange={(e) => setInstitucional(e.target.checked)} />
              <span>Plantilla institucional (se usa para el documento final). Admite marcadores como
                <code className="mx-1 text-xs">{"{{titulo}}"}</code>, <code className="text-xs">{"{{TABLA_CARACTERISTICAS}}"}</code> y
                <code className="ml-1 text-xs">{"{{BLOQUE_FIRMAS}}"}</code>.</span>
            </label>
          )}
          <Campo etiqueta="Archivo" ayuda="PDF, Word (.docx) o Markdown (.md): se extrae, fragmenta e indexa en la base vectorial.">
            <input type="file" accept=".pdf,.docx,.md,.markdown" className="block w-full text-sm" onChange={(e) => setArchivo(e.target.files?.[0] ?? null)} />
          </Campo>
          <Boton type="submit" className="w-full" disabled={enviando}>{enviando ? "Indexando…" : "Subir e indexar"}</Boton>
          {error && <Alerta tono="error" titulo="No se cargó el documento">{error}</Alerta>}
        </div>
      </Tarjeta>
    </form>
  );
}

function DetalleDocumento({ documento, alCambiar }: { documento: DocumentoRAG; alCambiar: (d?: DocumentoRAG | null) => void }) {
  const [fragmentos, setFragmentos] = useState<FragmentoRAG[]>([]);
  const [titulo, setTitulo] = useState(documento.titulo);
  const [tipo, setTipo] = useState(documento.tipo_documento);
  const [version, setVersion] = useState(documento.version);
  const [archivo, setArchivo] = useState<File | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [aviso, setAviso] = useState<string | null>(null);

  useEffect(() => {
    api.fragmentosRag(documento.id).then(setFragmentos).catch(() => setFragmentos([]));
  }, [documento.id, documento.fecha_indexacion]);

  const accion = async (fn: () => Promise<DocumentoRAG | null>, mensaje: string) => {
    setEnviando(true);
    setError(null);
    setAviso(null);
    try {
      const r = await fn();
      setAviso(mensaje);
      alCambiar(r);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setEnviando(false);
    }
  };
  const guardar = () => {
    const datos = new FormData();
    datos.append("titulo", titulo);
    datos.append("tipo_documento", tipo);
    datos.append("version", version);
    if (archivo) datos.append("archivo", archivo);
    return accion(() => api.cambioDocumentoRag(documento.id, datos), "Cambios guardados y vectores re-indexados.");
  };
  const reactivar = () => {
    const datos = new FormData();
    datos.append("activo", "true");
    return accion(() => api.cambioDocumentoRag(documento.id, datos), "Documento reactivado e indexado.");
  };

  return (
    <Tarjeta titulo={`Documento #${documento.id}`} acciones={
      <span className="text-xs text-slate-500">Indexado: {fechaCorta(documento.fecha_indexacion)}</span>
    }>
      <div className="space-y-4">
        <div className="grid gap-3 md:grid-cols-3">
          <Campo etiqueta="Título"><input className={claseCampo} value={titulo} onChange={(e) => setTitulo(e.target.value)} /></Campo>
          <Campo etiqueta="Tipo">
            <select className={claseCampo} value={tipo} onChange={(e) => setTipo(e.target.value)}>
              {Object.entries(TIPO_DOCUMENTO_RAG).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </Campo>
          <Campo etiqueta="Versión"><input className={claseCampo} value={version} onChange={(e) => setVersion(e.target.value)} /></Campo>
        </div>
        <Campo etiqueta="Reemplazar archivo (opcional)">
          <input type="file" accept=".pdf,.docx,.md,.markdown" className="block w-full text-sm" onChange={(e) => setArchivo(e.target.files?.[0] ?? null)} />
        </Campo>
        <div className="flex flex-wrap gap-3">
          {documento.activo ? (
            <>
              <Boton disabled={enviando} onClick={guardar}>Guardar y re-indexar</Boton>
              <Boton variante="secundario" disabled={enviando}
                onClick={() => accion(() => api.reindexarDocumentoRag(documento.id), "Re-indexación completada.")}>Re-indexar</Boton>
              <Boton variante="peligro" disabled={enviando}
                onClick={() => accion(() => api.bajaDocumentoRag(documento.id), "Baja registrada: vectores purgados del índice.")}>Dar de baja (purgar vectores)</Boton>
            </>
          ) : (
            <Boton disabled={enviando} onClick={reactivar}>Reactivar e indexar</Boton>
          )}
          <Boton variante="peligro" disabled={enviando} onClick={() => {
            if (window.confirm(`¿Eliminar definitivamente «${documento.titulo}» y sus vectores?`))
              void accion(() => api.bajaDocumentoRag(documento.id, true), "Documento eliminado.");
          }}>Eliminar definitivamente</Boton>
        </div>
        {aviso && <Alerta tono="exito" titulo={aviso} />}
        {error && <Alerta tono="error" titulo="Operación rechazada">{error}</Alerta>}
        <div>
          <p className="mb-2 text-xs font-semibold tracking-wide text-slate-500 uppercase">
            Fragmentos en el índice vectorial ({fragmentos.length})
          </p>
          {fragmentos.length === 0 ? <p className="text-sm text-slate-500">Sin vectores (documento dado de baja o sin indexar).</p> : (
            <ol className="max-h-80 space-y-2 overflow-auto">
              {fragmentos.map((f) => (
                <li key={f.numero} className="rounded-md bg-slate-50 p-2 text-xs ring-1 ring-slate-200">
                  <p className="mb-1 font-semibold text-slate-700">
                    #{f.numero}{f.pagina ? ` · pág. ${f.pagina}` : ""} · {f.dimension_embedding} dims
                  </p>
                  <p className="line-clamp-3 whitespace-pre-wrap text-slate-600">{f.contenido}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </Tarjeta>
  );
}
