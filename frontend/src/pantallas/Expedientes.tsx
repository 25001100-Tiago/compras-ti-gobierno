import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  api, conToken, rolActual, sesionActual, tienePermiso, type Bitacora, type DocumentoDescargado, type ExpedienteDetalle,
  type ExpedienteResumen, type Justificacion, type Oferta, type RequisitoNeutral, type RevisionDirectorOut,
  type SugerenciaInsumo,
} from "../api";
import { BitacoraVisor } from "../componentes/BitacoraVisor";
import { Alerta, Boton, Campo, Insignia, InsigniaEstado, Tarjeta, claseCampo } from "../componentes/ui";
import {
  AREA, CATEGORIA, CATEGORIA_MOTIVO, ESTILO_CALIFICACION, ETIQUETA_CALIFICACION, codigoObligatorio, fechaCorta, hashCorto,
} from "../dominio";

const EDITABLE_ANTES_DE_FIRMA = ["PENDIENTE_REVISION_DIRECTOR", "en_revision"];
const APROBADO = ["aprobado", "APROBADO_Y_FIRMADO"];

/** Vista del expediente: bandeja / listado, documento bajo revisión y acciones según el rol (v2). */
export function Expedientes({ expedienteInicial }: { expedienteInicial: number | null }) {
  const [soloBandeja, setSoloBandeja] = useState(tienePermiso("expedientes.firmar", "expedientes.visto_bueno"));
  const [lista, setLista] = useState<ExpedienteResumen[]>([]);
  const [seleccion, setSeleccion] = useState<number | null>(expedienteInicial);
  const [detalle, setDetalle] = useState<ExpedienteDetalle | null>(null);
  const [bitacora, setBitacora] = useState<Bitacora | null>(null);
  const [ofertaId, setOfertaId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cargarLista = useCallback(() => {
    api.listarExpedientes({ bandeja: soloBandeja }).then(setLista).catch((e: Error) => setError(e.message));
  }, [soloBandeja]);

  const cargarDetalle = useCallback((id: number) => {
    setError(null);
    api.expediente(id).then(setDetalle).catch((e: Error) => setError(e.message));
    if (tienePermiso("bitacora.ver", "bitacora.verificar")) api.bitacora(id).then(setBitacora).catch(() => setBitacora(null));
  }, []);

  useEffect(cargarLista, [cargarLista]);
  useEffect(() => {
    setDetalle(null);
    setBitacora(null);
    setOfertaId(null);
    if (seleccion != null) cargarDetalle(seleccion);
  }, [seleccion, cargarDetalle]);

  const oferta = detalle?.ofertas.find((o) => o.id === ofertaId) ?? null;
  const refrescar = () => {
    cargarLista();
    if (seleccion != null) cargarDetalle(seleccion);
  };
  const integridad = bitacora?.integridad_bitacora ?? detalle?.integridad_bitacora ?? false;

  return (
    <div className="grid gap-6 xl:grid-cols-[19rem_1fr]">
      <aside>
        <Tarjeta
          titulo={soloBandeja ? "Pendientes de acción" : "Expedientes"}
          acciones={<button className="text-xs text-blue-900 underline" onClick={cargarLista}>Actualizar</button>}
        >
          <div className="mb-3 flex gap-1 rounded-md bg-slate-100 p-1 text-xs font-medium" role="tablist">
            {[true, false].map((b) => (
              <button key={String(b)} role="tab" aria-selected={soloBandeja === b} onClick={() => setSoloBandeja(b)}
                className={`flex-1 rounded px-2 py-1 ${soloBandeja === b ? "bg-white text-blue-950 shadow-sm" : "text-slate-600"}`}>
                {b ? "Bandeja" : "Todos"}
              </button>
            ))}
          </div>
          {lista.length === 0 ? (
            <p className="text-sm text-slate-500">No hay expedientes.</p>
          ) : (
            <ul className="-mx-2 max-h-[70vh] space-y-1 overflow-auto">
              {lista.map((e) => (
                <li key={e.id}>
                  <button onClick={() => setSeleccion(e.id)}
                    className={`w-full rounded-md px-2 py-2 text-left transition ${seleccion === e.id ? "bg-blue-50 ring-1 ring-blue-200" : "hover:bg-slate-50"}`}>
                    <span className="block text-sm font-semibold text-slate-900">{e.codigo_expediente}</span>
                    <span className="block truncate text-xs text-slate-600">{e.titulo || e.unidad_requirente}</span>
                    <span className="mt-1 flex flex-wrap gap-1">
                      <InsigniaEstado estado={e.estado} texto={e.estado_display} />
                      {e.ofertas_pendientes_director > 0 && (
                        <Insignia className="bg-amber-50 text-amber-800 ring-amber-200">{e.ofertas_pendientes_director} dictamen(es)</Insignia>
                      )}
                      {(e.salida_de_escape_activa || e.ofertas_en_escape > 0) && (
                        <Insignia className="bg-red-50 text-red-800 ring-red-200">Escape</Insignia>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Tarjeta>
      </aside>

      <div className="min-w-0 space-y-6">
        {error && <Alerta tono="error" titulo="Error">{error}</Alerta>}
        {!detalle ? (
          <Alerta tono="info" titulo="Seleccione un expediente">
            Revise la especificación o el dictamen, el código de insumo, la justificación técnica y la bitácora.
          </Alerta>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold text-slate-900">{detalle.codigo_expediente}</h2>
                <p className="text-sm text-slate-600">
                  {detalle.unidad_requirente} · {AREA[detalle.area_tecnica] ?? "Área sin clasificar"}
                  {detalle.categoria_compra && ` · ${CATEGORIA[detalle.categoria_compra] ?? detalle.categoria_compra}`}
                </p>
              </div>
              <InsigniaEstado estado={detalle.estado} texto={detalle.estado_display} />
            </div>

            {detalle.ofertas.length > 0 && (
              <div className="flex flex-wrap gap-2" role="tablist">
                <Pestana activa={ofertaId == null} onClick={() => setOfertaId(null)}>Especificación técnica</Pestana>
                {detalle.ofertas.map((o) => (
                  <Pestana key={o.id} activa={ofertaId === o.id} onClick={() => setOfertaId(o.id)}>Dictamen · {o.nombre_proveedor}</Pestana>
                ))}
              </div>
            )}

            <AlertaEscape detalle={detalle} oferta={oferta} />

            {oferta ? (
              <>
                <VistaDictamen oferta={oferta} detalle={detalle} />
                <PanelDictamen detalle={detalle} oferta={oferta} integridad={integridad} alDecidir={refrescar} />
                <PanelDocumentoFinal detalle={detalle} oferta={oferta} alGenerar={refrescar} />
              </>
            ) : (
              <>
                <VistaEspecificacion detalle={detalle} />
                <PanelInsumo detalle={detalle} alCambiar={refrescar} />
                {detalle.justificacion_tecnica && <PanelJustificacion detalle={detalle} alCambiar={refrescar} />}
                <PanelAprobacion detalle={detalle} integridad={integridad} alDecidir={refrescar} />
                <PanelDocumentoFinal detalle={detalle} oferta={null} alGenerar={refrescar} />
              </>
            )}
            {tienePermiso("bitacora.ver", "bitacora.verificar") && <BitacoraVisor bitacora={bitacora} />}
          </>
        )}
      </div>
    </div>
  );
}

function Pestana({ activa, onClick, children }: { activa: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button role="tab" aria-selected={activa} onClick={onClick}
      className={`rounded-md px-3 py-1.5 text-sm font-medium ${activa ? "bg-blue-900 text-white" : "bg-white text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50"}`}>
      {children}
    </button>
  );
}

function useAccion() {
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ejecutar = async (fn: () => Promise<unknown>) => {
    setEnviando(true);
    setError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setEnviando(false);
    }
  };
  return { enviando, error, ejecutar, setError };
}

function AlertaEscape({ detalle, oferta }: { detalle: ExpedienteDetalle; oferta: Oferta | null }) {
  const motivo = oferta ? (oferta.salida_de_escape_activa ? oferta.motivo_salida_escape : "")
    : (detalle.salida_de_escape_activa ? detalle.motivo_salida_escape : "");
  if (!motivo) return null;
  return (
    <Alerta tono="error" titulo="⚠ Salida de Escape activada — los agentes no emitieron un documento automático">
      <p>{motivo}</p>
      <p className="mt-1 text-xs">No se puede firmar. El Director puede devolverlo con instrucciones o resolverlo manualmente.</p>
    </Alerta>
  );
}

// =========================================================================== especificación
function VistaEspecificacion({ detalle }: { detalle: ExpedienteDetalle }) {
  const b = detalle.borrador_especificacion;
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Tarjeta titulo="Requerimiento original (oficio)">
        <pre className="max-h-[28rem] overflow-auto font-sans text-sm leading-relaxed whitespace-pre-wrap text-slate-700">
          {detalle.oficio_solicitud_texto}
        </pre>
      </Tarjeta>
      <Tarjeta titulo="Especificación sin sesgos" acciones={
        <Insignia className={detalle.auditoria_antisesgo_aprobada ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-amber-50 text-amber-800 ring-amber-200"}>
          {detalle.auditoria_antisesgo_aprobada ? "Auditoría anti-sesgo aprobada" : "Auditoría pendiente"}
        </Insignia>
      }>
        {!b?.caracteristicas?.length ? (
          <p className="text-sm text-slate-500">Los agentes aún no producen un borrador.</p>
        ) : (
          <div className="space-y-4 text-sm">
            <div>
              <p className="font-semibold text-slate-900">{b.titulo}</p>
              {b.cantidad && <p className="text-slate-600">Cantidad: {b.cantidad} {b.unidad_medida ?? "unidad"}(es)</p>}
            </div>
            <table className="w-full text-left">
              <thead className="text-xs text-slate-500">
                <tr><th className="py-1.5 pr-3 font-medium">Característica</th><th className="py-1.5 font-medium">Especificación mínima</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {b.caracteristicas.map((c, i) => (
                  <tr key={i}><td className="py-1.5 pr-3 font-medium text-slate-800">{c.caracteristica}</td><td className="py-1.5 text-slate-700">{c.especificacion_minima}</td></tr>
                ))}
              </tbody>
            </table>
            {b.garantia && <p><span className="font-medium">Garantía:</span> {b.garantia}</p>}
            {b.condiciones_entrega && <p><span className="font-medium">Entrega:</span> {b.condiciones_entrega}</p>}
            {!!b.precedentes_citados?.length && <p className="text-xs text-slate-500">Precedentes (RAG): {b.precedentes_citados.join(" · ")}</p>}
          </div>
        )}
      </Tarjeta>
    </div>
  );
}

// =========================================================================== código de insumo
function PanelInsumo({ detalle, alCambiar }: { detalle: ExpedienteDetalle; alCambiar: () => void }) {
  const obligatorio = detalle.categoria_compra ? codigoObligatorio(detalle.categoria_compra) : true;
  const editable = tienePermiso("expedientes.procesar") && EDITABLE_ANTES_DE_FIRMA.includes(detalle.estado);
  const b = detalle.borrador_especificacion;
  const [consulta, setConsulta] = useState(b?.descripcion_bien || b?.titulo || "");
  const [sugerencias, setSugerencias] = useState<SugerenciaInsumo[] | null>(null);
  const [elegido, setElegido] = useState("");
  const [justificacion, setJustificacion] = useState("");
  const { enviando, error, ejecutar } = useAccion();

  useEffect(() => {
    setSugerencias(null);
    setElegido("");
  }, [detalle.id]);

  const buscar = () => ejecutar(async () => {
    const r = await api.sugerenciasInsumo(consulta, detalle.categoria_compra);
    setSugerencias(r.sugerencias);
    setElegido(r.sugerencias[0]?.codigo_insumo ?? "");
  });
  const guardar = (codigo: string | null) => ejecutar(async () => {
    await api.seleccionarInsumo(detalle.id, codigo, justificacion);
    setSugerencias(null);
    alCambiar();
  });
  const seleccionada = sugerencias?.find((s) => s.codigo_insumo === elegido);

  return (
    <Tarjeta titulo="Código de insumo" acciones={
      <Insignia className={obligatorio ? "bg-amber-50 text-amber-900 ring-amber-300" : "bg-sky-50 text-sky-800 ring-sky-200"}>
        {obligatorio ? "Obligatorio · equipo / accesorios" : "Opcional · software / desarrollo"}
      </Insignia>
    }>
      <div className="space-y-4 text-sm">
        {detalle.insumo ? (
          <div className="rounded-md bg-slate-50 p-3 ring-1 ring-slate-200">
            <p className="font-mono text-base font-semibold text-blue-900">{detalle.insumo.codigo_insumo}</p>
            <p className="text-slate-700">{detalle.insumo.nombre}</p>
            <p className="text-xs text-slate-500">Renglón presupuestario {detalle.insumo.renglon_presupuestario}</p>
          </div>
        ) : obligatorio ? (
          <Alerta tono="aviso" titulo="Sin código de insumo: la categoría lo exige para poder firmar." />
        ) : (
          <p className="text-slate-600">No aplica: la categoría «{CATEGORIA[detalle.categoria_compra] ?? "—"}» hace opcional el código.</p>
        )}

        {editable && (
          <div className="space-y-3 border-t border-slate-100 pt-4">
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-64 flex-1">
                <Campo etiqueta="Buscar sugerencias del catálogo">
                  <input className={claseCampo} value={consulta} onChange={(e) => setConsulta(e.target.value)} />
                </Campo>
              </div>
              <Boton variante="secundario" disabled={enviando || consulta.trim().length < 2} onClick={buscar}>Sugerir códigos</Boton>
              {!obligatorio && detalle.insumo && (
                <Boton variante="peligro" disabled={enviando} onClick={() => guardar(null)}>Retirar código (no aplica)</Boton>
              )}
            </div>
            {sugerencias && (sugerencias.length === 0 ? (
              <Alerta tono="aviso" titulo="Sin sugerencias para esa búsqueda y categoría." />
            ) : (
              <>
                <Campo etiqueta="Top 5 sugerencias (puntaje de coincidencia)">
                  <select className={claseCampo} value={elegido} onChange={(e) => setElegido(e.target.value)}>
                    {sugerencias.map((s) => (
                      <option key={s.codigo_insumo} value={s.codigo_insumo}>
                        {s.codigo_insumo} — {s.nombre} · {(s.puntaje * 100).toFixed(0)} % · renglón {s.renglon_presupuestario}
                      </option>
                    ))}
                  </select>
                </Campo>
                {seleccionada && <p className="text-xs text-slate-600">{seleccionada.descripcion_tecnica}</p>}
                <Campo etiqueta="Justificación de la selección (queda en la bitácora)">
                  <input className={claseCampo} value={justificacion} onChange={(e) => setJustificacion(e.target.value)} />
                </Campo>
                <Boton disabled={enviando || !elegido} onClick={() => guardar(elegido)}>Guardar código {elegido}</Boton>
              </>
            ))}
          </div>
        )}
        {error && <Alerta tono="error" titulo="No se guardó el código">{error}</Alerta>}
      </div>
    </Tarjeta>
  );
}

// =========================================================================== justificación técnica
function PanelJustificacion({ detalle, alCambiar }: { detalle: ExpedienteDetalle; alCambiar: () => void }) {
  const resumen = detalle.justificacion_tecnica!;
  const puedeGestionar = tienePermiso("justificaciones.gestionar");
  const [j, setJ] = useState<Justificacion | null>(null);
  const [editando, setEditando] = useState(false);
  const [motivo, setMotivo] = useState("");
  const [categoria, setCategoria] = useState("compatibilidad");
  const [requisitos, setRequisitos] = useState<RequisitoNeutral[]>([]);
  const [observaciones, setObservaciones] = useState("");
  const { enviando, error, ejecutar } = useAccion();

  const cargar = useCallback(() => {
    if (puedeGestionar) api.justificacion(detalle.id).then(setJ).catch(() => setJ(null));
  }, [detalle.id, puedeGestionar]);
  useEffect(cargar, [cargar]);

  const abrirEdicion = () => {
    if (!j) return;
    setMotivo(j.motivo_tecnico);
    setCategoria(j.categoria_motivo || "compatibilidad");
    const marcas = j.marcas_detectadas.map((m) => m.fragmento);
    setRequisitos(j.requisitos_neutrales.length ? j.requisitos_neutrales : marcas.map((m) => ({ marca: m, requisito_funcional: "" })));
    setEditando(true);
  };
  const guardar = () => ejecutar(async () => {
    setJ(await api.editarJustificacion(detalle.id, { motivo_tecnico: motivo, categoria_motivo: categoria, requisitos_neutrales: requisitos }));
    setEditando(false);
    alCambiar();
  });
  const aprobar = () => ejecutar(async () => {
    setJ(await api.aprobarJustificacion(detalle.id, observaciones));
    alCambiar();
  });

  const yo = sesionActual()?.usuario.id;
  const documentoYo = j?.actualizado_por?.id === yo;
  const aprobable = j && ["propuesta", "documentada"].includes(j.estado) && j.editable;
  const estilo = resumen.estado === "aprobada" ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-amber-50 text-amber-800 ring-amber-200";

  return (
    <Tarjeta titulo="Justificación técnica de marcas (anexo)" acciones={<Insignia className={estilo}>{resumen.estado_display}</Insignia>}>
      <div className="space-y-4 text-sm">
        <Alerta tono="info" titulo={`El oficio menciona: ${resumen.marcas_detectadas.join(", ")}`}>
          La marca vive solo en este anexo. La especificación y el dictamen usan los requisitos funcionales neutrales.
          Debe aprobarse antes de la firma técnica, y quien la documentó no puede aprobarla.
        </Alerta>
        {!puedeGestionar && <p className="text-slate-600">Sello en bitácora: {resumen.sellada ? "verificado" : "no verificado"}.</p>}
        {j && !editando && (
          <>
            <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[10rem_1fr]">
              <dt className="font-medium text-slate-500">Motivo técnico</dt>
              <dd className="text-slate-800">{j.motivo_tecnico || <em className="text-amber-700">Pendiente de documentar</em>}</dd>
              <dt className="font-medium text-slate-500">Categoría</dt>
              <dd>{CATEGORIA_MOTIVO[j.categoria_motivo] ?? "—"}</dd>
              <dt className="font-medium text-slate-500">Documentada por</dt>
              <dd>{j.actualizado_por?.nombre_completo ?? (j.propuesta_por_agente ? "Propuesta del agente" : "—")} · versión {j.version}</dd>
              <dt className="font-medium text-slate-500">Aprobada por</dt>
              <dd>{j.aprobado_por ? `${j.aprobado_por.nombre_completo} · ${fechaCorta(j.fecha_aprobacion)}` : "—"}</dd>
              <dt className="font-medium text-slate-500">Sello SHA-256</dt>
              <dd className="font-mono text-xs">{hashCorto(j.sello.hash_bitacora ?? "")} {j.sello.verificado ? "✓ verificado" : "✗ no coincide"}</dd>
            </dl>
            <table className="w-full text-left">
              <thead className="text-xs text-slate-500"><tr><th className="py-1.5 pr-3 font-medium">Mención del oficio</th><th className="py-1.5 font-medium">Requisito funcional neutral</th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {j.requisitos_neutrales.map((r, i) => (
                  <tr key={i}><td className="py-1.5 pr-3 font-medium">{r.marca}</td><td className="py-1.5 text-slate-700">{r.requisito_funcional}</td></tr>
                ))}
              </tbody>
            </table>
            {j.editable && (
              <div className="flex flex-wrap items-end gap-3 border-t border-slate-100 pt-4">
                <Boton variante="secundario" disabled={enviando} onClick={abrirEdicion}>Documentar / editar</Boton>
                {aprobable && (
                  <>
                    <div className="min-w-64 flex-1">
                      <Campo etiqueta="Observaciones de la aprobación (opcional)">
                        <input className={claseCampo} value={observaciones} onChange={(e) => setObservaciones(e.target.value)} />
                      </Campo>
                    </div>
                    <Boton disabled={enviando || documentoYo} onClick={aprobar}
                      title={documentoYo ? "Quien documentó la justificación no puede aprobarla" : undefined}>
                      ✓ Aprobar justificación
                    </Boton>
                  </>
                )}
              </div>
            )}
            {aprobable && documentoYo && (
              <p className="text-xs text-amber-800">Usted documentó la versión vigente: otra persona (analista de TI o Director) debe aprobarla.</p>
            )}
          </>
        )}
        {editando && (
          <div className="space-y-3">
            <Campo etiqueta="Motivo técnico / operativo" ayuda="Mínimo 30 caracteres; p. ej. integración nativa con el tenant institucional.">
              <textarea rows={3} className={claseCampo} value={motivo} onChange={(e) => setMotivo(e.target.value)} />
            </Campo>
            <Campo etiqueta="Categoría del motivo">
              <select className={claseCampo} value={categoria} onChange={(e) => setCategoria(e.target.value)}>
                {Object.entries(CATEGORIA_MOTIVO).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </Campo>
            {requisitos.map((r, i) => (
              <div key={i} className="grid gap-2 sm:grid-cols-[12rem_1fr_auto]">
                <input className={claseCampo} value={r.marca} aria-label="Mención del oficio"
                  onChange={(e) => setRequisitos(requisitos.map((x, k) => (k === i ? { ...x, marca: e.target.value } : x)))} />
                <input className={claseCampo} value={r.requisito_funcional} placeholder="Requisito funcional sin marcas" aria-label="Requisito funcional neutral"
                  onChange={(e) => setRequisitos(requisitos.map((x, k) => (k === i ? { ...x, requisito_funcional: e.target.value } : x)))} />
                <button className="text-xs text-red-700 underline" onClick={() => setRequisitos(requisitos.filter((_, k) => k !== i))}>Quitar</button>
              </div>
            ))}
            <div className="flex flex-wrap gap-3">
              <Boton variante="secundario" onClick={() => setRequisitos([...requisitos, { marca: "", requisito_funcional: "" }])}>+ Requisito</Boton>
              <Boton disabled={enviando || motivo.trim().length < 30} onClick={guardar}>Guardar y sellar en bitácora</Boton>
              <Boton variante="secundario" onClick={() => setEditando(false)}>Cancelar</Boton>
            </div>
          </div>
        )}
        {error && <Alerta tono="error" titulo="Operación rechazada">{error}</Alerta>}
      </div>
    </Tarjeta>
  );
}

// =========================================================================== firma técnica → Vo.Bo.
function PanelAprobacion({ detalle, integridad, alDecidir }: { detalle: ExpedienteDetalle; integridad: boolean; alDecidir: () => void }) {
  const rol = rolActual();
  const [observaciones, setObservaciones] = useState("");
  const { enviando, error, ejecutar } = useAccion();
  const enEscape = detalle.salida_de_escape_activa;
  const justificacionPendiente = detalle.justificacion_tecnica && detalle.justificacion_tecnica.estado !== "aprobada";
  const faltaInsumo = detalle.codigo_insumo_obligatorio && !detalle.insumo;
  const puedeFirmar = rol === "analista_ti" && tienePermiso("expedientes.firmar") && EDITABLE_ANTES_DE_FIRMA.includes(detalle.estado);
  const puedeVobo = rol === "directordti" && tienePermiso("expedientes.visto_bueno") && detalle.estado === "pendiente_visto_bueno";
  const firmadoPorMi = detalle.firmado_por?.id === sesionActual()?.usuario.id;
  const bloqueos = [
    enEscape && "Salida de Escape activa",
    !integridad && "La bitácora no es íntegra",
    !detalle.auditoria_antisesgo_aprobada && "Auditoría anti-sesgo no aprobada",
    faltaInsumo && "Falta el código de insumo obligatorio",
    justificacionPendiente && "La Justificación Técnica no está aprobada",
  ].filter(Boolean) as string[];

  return (
    <Tarjeta titulo="Flujo de aprobación: Firma Técnica → Visto Bueno">
      <ol className="mb-4 grid gap-3 text-sm sm:grid-cols-2">
        <Etapa titulo="1. Firma Técnica (analista_ti)" hecho={!!detalle.firmado_por}
          detalle={detalle.firmado_por ? `${detalle.firmado_por.nombre_completo} · ${fechaCorta(detalle.fecha_firma)}` : "Pendiente"} />
        <Etapa titulo="2. Visto Bueno (directordti)" hecho={APROBADO.includes(detalle.estado)}
          detalle={APROBADO.includes(detalle.estado)
            ? `${detalle.visto_bueno_por?.nombre_completo ?? "Director(a) de TI"} · ${fechaCorta(detalle.fecha_visto_bueno ?? detalle.fecha_firma_director)}`
            : "Pendiente"} />
      </ol>
      {detalle.estado === "en_revision" && detalle.observaciones_visto_bueno && (
        <div className="mb-4"><Alerta tono="aviso" titulo="Devuelto por el Director de TI">{detalle.observaciones_visto_bueno}</Alerta></div>
      )}
      {puedeFirmar && (
        <div className="space-y-3">
          {bloqueos.length > 0 && <Alerta tono="aviso" titulo="Antes de firmar">{bloqueos.join(" · ")}</Alerta>}
          <Boton disabled={enviando || bloqueos.length > 0} onClick={() => ejecutar(async () => { await api.firmarExpediente(detalle.id); alDecidir(); })}>
            ✓ Firmar Expediente
          </Boton>
        </div>
      )}
      {puedeVobo && (
        <div className="space-y-3">
          {firmadoPorMi && <Alerta tono="aviso" titulo="Segregación de funciones: usted firmó técnicamente este expediente." />}
          <Campo etiqueta="Observaciones" ayuda="Obligatorias para devolver (mín. 10 caracteres); la firma técnica queda sin efecto.">
            <textarea rows={3} className={claseCampo} value={observaciones} onChange={(e) => setObservaciones(e.target.value)} />
          </Campo>
          <div className="flex flex-wrap gap-3">
            <Boton disabled={enviando || !integridad || firmadoPorMi}
              onClick={() => ejecutar(async () => { await api.vistoBueno(detalle.id, true, observaciones); alDecidir(); })}>
              ✓ Dar Visto Bueno
            </Boton>
            <Boton variante="peligro" disabled={enviando || observaciones.trim().length < 10}
              onClick={() => ejecutar(async () => { await api.vistoBueno(detalle.id, false, observaciones); alDecidir(); })}>
              Devolver con observaciones
            </Boton>
          </div>
        </div>
      )}
      {!puedeFirmar && !puedeVobo && !APROBADO.includes(detalle.estado) && (
        <p className="text-sm text-slate-500">
          {detalle.estado === "pendiente_visto_bueno" ? "En espera del Visto Bueno del Director de TI."
            : EDITABLE_ANTES_DE_FIRMA.includes(detalle.estado) ? "En espera de la Firma Técnica del analista de TI."
            : "Los agentes aún trabajan en el expediente o requiere intervención humana."}
        </p>
      )}
      {error && <div className="mt-4"><Alerta tono="error" titulo="No se registró la acción">{error}</Alerta></div>}
    </Tarjeta>
  );
}

function Etapa({ titulo, hecho, detalle }: { titulo: string; hecho: boolean; detalle: string }) {
  return (
    <li className={`rounded-md p-3 ring-1 ${hecho ? "bg-emerald-50 ring-emerald-200" : "bg-slate-50 ring-slate-200"}`}>
      <p className="font-semibold text-slate-900">{hecho ? "✓ " : "○ "}{titulo}</p>
      <p className="text-xs text-slate-600">{detalle}</p>
    </li>
  );
}

// =========================================================================== documento final
function PanelDocumentoFinal({ detalle, oferta, alGenerar }: { detalle: ExpedienteDetalle; oferta: Oferta | null; alGenerar: () => void }) {
  const [formato, setFormato] = useState<"docx" | "pdf">("docx");
  const [resultado, setResultado] = useState<DocumentoDescargado | null>(null);
  const { enviando, error, ejecutar } = useAccion();
  useEffect(() => setResultado(null), [detalle.id, oferta?.id]);

  const listo = oferta ? oferta.aprobado_por_director && !!oferta.hash_dictamen_final : APROBADO.includes(detalle.estado) && detalle.aprobado_por_director;
  const urlOficial = oferta ? oferta.url_dictamen_docx : detalle.url_especificacion_docx;
  if (!listo) return null;
  return (
    <Tarjeta titulo={`Documento final — ${oferta ? "Dictamen técnico" : "Especificación técnica"}`}>
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">
          Se llena la plantilla institucional activa de la Base de Conocimiento con los datos aprobados, el anexo de
          justificación (si aplica) y el bloque de firmas con el hash de verificación de la bitácora.
        </p>
        {tienePermiso("plantillas.generar") ? (
          <div className="flex flex-wrap items-end gap-3">
            <Campo etiqueta="Formato">
              <select className={claseCampo} value={formato} onChange={(e) => setFormato(e.target.value as "docx" | "pdf")}>
                <option value="docx">Word (.docx)</option>
                <option value="pdf">PDF</option>
              </select>
            </Campo>
            <Boton disabled={enviando} onClick={() => ejecutar(async () => {
              setResultado(await api.generarDocumento(detalle.id, formato, oferta ? "dictamen" : "especificacion", oferta?.id ?? null));
              alGenerar();
            })}>
              ⬇ Descargar Plantilla Final
            </Boton>
          </div>
        ) : (
          <p className="text-xs text-slate-500">La generación desde plantilla corresponde al analista de TI (permiso «generar plantillas»).</p>
        )}
        {urlOficial && tienePermiso("documentos.descargar") && (
          <a className="inline-block text-xs text-blue-900 underline" href={conToken(urlOficial)}>Formato estándar del sistema (.docx)</a>
        )}
        {resultado && (
          <Alerta tono="exito" titulo={`Generado: ${resultado.nombre}`}>
            <p className="text-xs">Plantilla: {resultado.origenPlantilla}</p>
            <p className="font-mono text-[11px] break-all">Hash de verificación: {resultado.hashVerificacion}</p>
            <p className="font-mono text-[11px] break-all">SHA-256 del archivo: {resultado.hashDocumento}</p>
          </Alerta>
        )}
        {error && <Alerta tono="error" titulo="No se generó el documento">{error}</Alerta>}
      </div>
    </Tarjeta>
  );
}

// =========================================================================== dictamen
function VistaDictamen({ oferta, detalle }: { oferta: Oferta; detalle: ExpedienteDetalle }) {
  const estilo = oferta.dictamen_binario === "SI_CUMPLE" ? "bg-emerald-700" : oferta.dictamen_binario === "NO_CUMPLE" ? "bg-red-700" : "bg-slate-500";
  return (
    <Tarjeta titulo={`Evaluación requisito por requisito — ${oferta.nombre_proveedor}`}
      acciones={<span className={`rounded-md px-3 py-1 text-sm font-bold text-white ${estilo}`}>DICTAMEN: {oferta.dictamen_display}</span>}>
      <p className="mb-3 text-xs text-slate-500">
        NIT {oferta.nit_proveedor} · Q {Number(oferta.monto_ofertado_gtq).toLocaleString("es-GT", { minimumFractionDigits: 2 })} ·
        Especificación: {detalle.borrador_especificacion.titulo}. Superar el mínimo es válido y cuenta como cumplimiento.
      </p>
      {oferta.matriz_evaluacion.length === 0 ? (
        <p className="text-sm text-slate-500">Sin matriz de evaluación.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3 font-medium">Requisito</th><th className="py-2 pr-3 font-medium">Mínimo exigido</th>
                <th className="py-2 pr-3 font-medium">Ofertado</th><th className="py-2 pr-3 font-medium">Pág.</th><th className="py-2 font-medium">Calificación</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {oferta.matriz_evaluacion.map((it, i) => (
                <tr key={i} className="align-top">
                  <td className="py-2 pr-3 font-medium text-slate-900">{it.requisito}</td>
                  <td className="py-2 pr-3 text-slate-700">{it.especificacion_minima}</td>
                  <td className="py-2 pr-3 text-slate-700">“{it.ofertado_por_proveedor}”</td>
                  <td className="py-2 pr-3"><span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">p. {it.pagina_evidencia}</span></td>
                  <td className="py-2"><Insignia className={ESTILO_CALIFICACION[it.calificacion_item]}>{ETIQUETA_CALIFICACION[it.calificacion_item]}</Insignia></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {oferta.hash_dictamen_final && <p className="mt-3 font-mono text-[11px] break-all text-slate-500">Sello del dictamen: {oferta.hash_dictamen_final}</p>}
    </Tarjeta>
  );
}

function PanelDictamen({ detalle, oferta, integridad, alDecidir }: { detalle: ExpedienteDetalle; oferta: Oferta; integridad: boolean; alDecidir: () => void }) {
  const [nombre, setNombre] = useState(sesionActual()?.usuario.nombre_completo ?? "");
  const [clave, setClave] = useState("");
  const [observaciones, setObservaciones] = useState("");
  const [resultado, setResultado] = useState<RevisionDirectorOut | null>(null);
  const { enviando, error, ejecutar } = useAccion();
  useEffect(() => setResultado(null), [oferta.id]);

  if (!tienePermiso("dictamenes.revisar")) return null;
  if (oferta.aprobado_por_director) return <Alerta tono="exito" titulo="Dictamen aprobado por el Director de TI" />;
  const decidir = (accion: "aprobar_y_firmar" | "solicitar_correccion") => ejecutar(async () => {
    setResultado(await api.revisionDirector(detalle.id, { accion, nombre_director: nombre, observaciones, oferta_id: oferta.id }, clave));
    alDecidir();
  });
  return (
    <Tarjeta titulo="Revisión del Director de TI — Dictamen técnico">
      <div className="grid gap-4 md:grid-cols-2">
        <Campo etiqueta="Nombre del Director(a) de TI">
          <input className={claseCampo} value={nombre} onChange={(e) => setNombre(e.target.value)} autoComplete="name" />
        </Campo>
        <Campo etiqueta="Clave de firma" ayuda="Se valida en el servidor; no se almacena en el navegador.">
          <input type="password" className={claseCampo} value={clave} onChange={(e) => setClave(e.target.value)} autoComplete="off" />
        </Campo>
        <div className="md:col-span-2">
          <Campo etiqueta="Observaciones" ayuda="Obligatorias para solicitar corrección: los agentes re-evalúan con ellas.">
            <textarea rows={3} className={claseCampo} value={observaciones} onChange={(e) => setObservaciones(e.target.value)} />
          </Campo>
        </div>
        <div className="flex flex-wrap gap-3 md:col-span-2">
          <Boton disabled={!oferta.pendiente_director || !integridad || enviando || nombre.trim().length < 3 || !clave}
            onClick={() => decidir("aprobar_y_firmar")}>✓ Aprobar dictamen</Boton>
          <Boton variante="peligro" disabled={enviando || nombre.trim().length < 3 || !clave || observaciones.trim().length < 10}
            onClick={() => decidir("solicitar_correccion")}>Solicitar corrección</Boton>
        </div>
      </div>
      {error && <div className="mt-4"><Alerta tono="error" titulo="No se registró la decisión">{error}</Alerta></div>}
      {resultado && (
        <div className="mt-4">
          <Alerta tono="exito" titulo="Decisión registrada">
            <p className="font-mono text-[11px] break-all">Registro en bitácora: {resultado.hash_bitacora}</p>
          </Alerta>
        </div>
      )}
    </Tarjeta>
  );
}
