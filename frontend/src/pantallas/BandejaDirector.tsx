import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  api, conToken, sesionActual, type Bitacora, type ExpedienteDetalle, type ExpedienteResumen, type Oferta,
  type RevisionDirectorOut,
} from "../api";
import { BitacoraVisor } from "../componentes/BitacoraVisor";
import { Alerta, Boton, Campo, Insignia, InsigniaEstado, Tarjeta, claseCampo } from "../componentes/ui";
import { AREA, ESTILO_CALIFICACION, ETIQUETA_CALIFICACION } from "../dominio";

/** Documento bajo revisión: la especificación del expediente o el dictamen de una oferta. */
type Documento = { tipo: "especificacion" } | { tipo: "dictamen"; oferta: Oferta };

export function BandejaDirector({ expedienteInicial }: { expedienteInicial: number | null }) {
  const [bandeja, setBandeja] = useState<ExpedienteResumen[]>([]);
  const [seleccion, setSeleccion] = useState<number | null>(expedienteInicial);
  const [detalle, setDetalle] = useState<ExpedienteDetalle | null>(null);
  const [bitacora, setBitacora] = useState<Bitacora | null>(null);
  const [ofertaId, setOfertaId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cargarBandeja = useCallback(() => {
    api.listarExpedientes({ bandeja: true }).then(setBandeja).catch((e: Error) => setError(e.message));
  }, []);

  const cargarDetalle = useCallback((id: number) => {
    setError(null);
    api.expediente(id).then(setDetalle).catch((e: Error) => setError(e.message));
    api.bitacora(id).then(setBitacora).catch(() => setBitacora(null));
  }, []);

  useEffect(cargarBandeja, [cargarBandeja]);
  useEffect(() => {
    setDetalle(null);
    setBitacora(null);
    setOfertaId(null);
    if (seleccion != null) cargarDetalle(seleccion);
  }, [seleccion, cargarDetalle]);

  const oferta = detalle?.ofertas.find((o) => o.id === ofertaId) ?? null;
  const documento: Documento | null = detalle
    ? oferta ? { tipo: "dictamen", oferta } : { tipo: "especificacion" }
    : null;

  const alDecidir = () => {
    cargarBandeja();
    if (seleccion != null) cargarDetalle(seleccion);
  };

  return (
    <div className="grid gap-6 xl:grid-cols-[18rem_1fr]">
      <aside>
        <Tarjeta titulo="Pendientes de firma" acciones={<button className="text-xs text-blue-900 underline" onClick={cargarBandeja}>Actualizar</button>}>
          {bandeja.length === 0 ? (
            <p className="text-sm text-slate-500">No hay documentos pendientes.</p>
          ) : (
            <ul className="-mx-2 space-y-1">
              {bandeja.map((e) => (
                <li key={e.id}>
                  <button
                    onClick={() => setSeleccion(e.id)}
                    className={`w-full rounded-md px-2 py-2 text-left transition ${seleccion === e.id ? "bg-blue-50 ring-1 ring-blue-200" : "hover:bg-slate-50"}`}
                  >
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
          <Alerta tono="info" titulo="Seleccione un expediente de la bandeja">
            Revise la especificación o el dictamen, verifique la bitácora y firme el documento oficial.
          </Alerta>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold text-slate-900">{detalle.codigo_expediente}</h2>
                <p className="text-sm text-slate-600">
                  {detalle.unidad_requirente} · {AREA[detalle.area_tecnica] ?? "Área sin clasificar"}
                </p>
              </div>
              <InsigniaEstado estado={detalle.estado} texto={detalle.estado_display} />
            </div>

            {detalle.ofertas.length > 0 && (
              <div className="flex flex-wrap gap-2" role="tablist">
                <PestanaDoc activa={ofertaId == null} onClick={() => setOfertaId(null)}>Especificación técnica</PestanaDoc>
                {detalle.ofertas.map((o) => (
                  <PestanaDoc key={o.id} activa={ofertaId === o.id} onClick={() => setOfertaId(o.id)}>
                    Dictamen · {o.nombre_proveedor}
                  </PestanaDoc>
                ))}
              </div>
            )}

            <AlertaEscape detalle={detalle} oferta={oferta} />

            {documento?.tipo === "dictamen" ? (
              <VistaDictamen oferta={documento.oferta} detalle={detalle} />
            ) : (
              <VistaEspecificacion detalle={detalle} />
            )}

            <PanelFirma detalle={detalle} oferta={oferta} integridad={bitacora?.integridad_bitacora ?? false} alDecidir={alDecidir} />
            <BitacoraVisor bitacora={bitacora} />
          </>
        )}
      </div>
    </div>
  );
}

function PestanaDoc({ activa, onClick, children }: { activa: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      role="tab"
      aria-selected={activa}
      onClick={onClick}
      className={`rounded-md px-3 py-1.5 text-sm font-medium ${activa ? "bg-blue-900 text-white" : "bg-white text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50"}`}
    >
      {children}
    </button>
  );
}

function AlertaEscape({ detalle, oferta }: { detalle: ExpedienteDetalle; oferta: Oferta | null }) {
  const motivo = oferta ? (oferta.salida_de_escape_activa ? oferta.motivo_salida_escape : "")
    : (detalle.salida_de_escape_activa ? detalle.motivo_salida_escape : "");
  if (!motivo) return null;
  return (
    <Alerta tono="error" titulo="⚠ Salida de Escape activada — los agentes no emitieron un documento automático">
      <p>{motivo}</p>
      <p className="mt-1 text-xs">No se puede firmar. Solicite corrección con instrucciones o resuelva el caso manualmente.</p>
    </Alerta>
  );
}

function VistaEspecificacion({ detalle }: { detalle: ExpedienteDetalle }) {
  const b = detalle.borrador_especificacion;
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Tarjeta titulo="Requerimiento original (oficio)">
        <pre className="max-h-[32rem] overflow-auto font-sans text-sm leading-relaxed whitespace-pre-wrap text-slate-700">
          {detalle.oficio_solicitud_texto}
        </pre>
      </Tarjeta>
      <Tarjeta
        titulo="Especificación sin sesgos"
        acciones={
          <Insignia className={detalle.auditoria_antisesgo_aprobada ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-amber-50 text-amber-800 ring-amber-200"}>
            {detalle.auditoria_antisesgo_aprobada ? "Auditoría anti-sesgo aprobada" : "Auditoría pendiente"}
          </Insignia>
        }
      >
        {!b?.caracteristicas?.length ? (
          <p className="text-sm text-slate-500">Los agentes aún no producen un borrador.</p>
        ) : (
          <div className="space-y-4 text-sm">
            <div>
              <p className="font-semibold text-slate-900">{b.titulo}</p>
              {b.cantidad && <p className="text-slate-600">Cantidad: {b.cantidad} {b.unidad_medida ?? "unidad"}(es)</p>}
            </div>
            {detalle.insumo ? (
              <div className="rounded-md bg-slate-50 p-3 ring-1 ring-slate-200">
                <p className="text-xs font-semibold tracking-wide text-slate-500 uppercase">Código de insumo</p>
                <p className="font-mono text-base font-semibold text-blue-900">{detalle.insumo.codigo_insumo}</p>
                <p className="text-slate-700">{detalle.insumo.nombre}</p>
                <p className="text-xs text-slate-500">Renglón presupuestario {detalle.insumo.renglon_presupuestario}</p>
              </div>
            ) : (
              <Alerta tono="aviso" titulo="Sin código de insumo asignado" />
            )}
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
            {!!b.precedentes_citados?.length && (
              <p className="text-xs text-slate-500">Precedentes (RAG): {b.precedentes_citados.join(" · ")}</p>
            )}
          </div>
        )}
      </Tarjeta>
    </div>
  );
}

function VistaDictamen({ oferta, detalle }: { oferta: Oferta; detalle: ExpedienteDetalle }) {
  const estiloDictamen = oferta.dictamen_binario === "SI_CUMPLE" ? "bg-emerald-700" : oferta.dictamen_binario === "NO_CUMPLE" ? "bg-red-700" : "bg-slate-500";
  return (
    <Tarjeta
      titulo={`Evaluación requisito por requisito — ${oferta.nombre_proveedor}`}
      acciones={<span className={`rounded-md px-3 py-1 text-sm font-bold text-white ${estiloDictamen}`}>DICTAMEN: {oferta.dictamen_display}</span>}
    >
      <p className="mb-3 text-xs text-slate-500">
        NIT {oferta.nit_proveedor} · Q {Number(oferta.monto_ofertado_gtq).toLocaleString("es-GT", { minimumFractionDigits: 2 })} ·
        Especificación: {detalle.borrador_especificacion.titulo}. Regla de producto superior: superar el mínimo es válido y cuenta como cumplimiento.
      </p>
      {oferta.matriz_evaluacion.length === 0 ? (
        <p className="text-sm text-slate-500">Sin matriz de evaluación.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3 font-medium">Requisito</th>
                <th className="py-2 pr-3 font-medium">Mínimo exigido</th>
                <th className="py-2 pr-3 font-medium">Ofertado</th>
                <th className="py-2 pr-3 font-medium">Pág.</th>
                <th className="py-2 font-medium">Calificación</th>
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
      {oferta.hash_dictamen_final && (
        <p className="mt-3 font-mono text-[11px] break-all text-slate-500">Sello del dictamen: {oferta.hash_dictamen_final}</p>
      )}
    </Tarjeta>
  );
}

function PanelFirma({ detalle, oferta, integridad, alDecidir }: {
  detalle: ExpedienteDetalle;
  oferta: Oferta | null;
  integridad: boolean;
  alDecidir: () => void;
}) {
  const [nombre, setNombre] = useState("");
  const [clave, setClave] = useState("");
  const [observaciones, setObservaciones] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resultado, setResultado] = useState<RevisionDirectorOut | null>(null);

  useEffect(() => {
    setResultado(null);
    setError(null);
  }, [detalle.id, oferta?.id]);

  const urlFirmado = oferta ? oferta.url_dictamen_docx : detalle.url_especificacion_docx;
  const enEscape = oferta ? oferta.salida_de_escape_activa : detalle.salida_de_escape_activa;
  // v2: la especificación recibe el Vo.Bo. del Director solo después de la firma técnica del analista de TI.
  const listo = oferta ? oferta.pendiente_director : detalle.estado === "pendiente_visto_bueno";
  const puedeFirmar = listo && !enEscape && integridad;
  const rol = sesionActual()?.usuario.rol;
  const pendienteFirmaTecnica = !oferta && ["PENDIENTE_REVISION_DIRECTOR", "en_revision"].includes(detalle.estado);

  const firmarTecnicamente = async () => {
    setEnviando(true);
    setError(null);
    try {
      await api.firmarExpediente(detalle.id);
      alDecidir();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  const decidir = async (accion: "aprobar_y_firmar" | "solicitar_correccion") => {
    setEnviando(true);
    setError(null);
    try {
      const r = await api.revisionDirector(detalle.id, { accion, nombre_director: nombre, observaciones, oferta_id: oferta?.id ?? null }, clave);
      setResultado(r);
      if (r.url_descarga) window.location.assign(conToken(r.url_descarga));
      alDecidir();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  if (pendienteFirmaTecnica && rol === "analista_ti") {
    return (
      <Tarjeta titulo="Firma técnica del Analista de TI — Especificación técnica">
        {detalle.estado === "en_revision" && (
          <div className="mb-4"><Alerta tono="aviso" titulo="Devuelto por el Director de TI">{detalle.observaciones_visto_bueno}</Alerta></div>
        )}
        <Boton disabled={enviando || enEscape || !integridad} onClick={firmarTecnicamente}>
          ✓ Firmar técnicamente y enviar a Vo.Bo. del Director
        </Boton>
        {error && <div className="mt-4"><Alerta tono="error" titulo="No se registró la firma">{error}</Alerta></div>}
      </Tarjeta>
    );
  }

  return (
    <Tarjeta titulo={`Revisión y firma del Director de TI — ${oferta ? "Dictamen técnico" : "Especificación técnica"}`}>
      {urlFirmado ? (
        <Alerta tono="exito" titulo="Documento aprobado y firmado">
          <a className="font-semibold underline" href={conToken(urlFirmado)}>Descargar Word oficial (.docx)</a>
        </Alerta>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <Campo etiqueta="Nombre del Director(a) de TI">
            <input className={claseCampo} value={nombre} onChange={(e) => setNombre(e.target.value)} autoComplete="name" />
          </Campo>
          <Campo etiqueta="Clave de firma" ayuda="Se valida en el servidor; no se almacena en el navegador.">
            <input type="password" className={claseCampo} value={clave} onChange={(e) => setClave(e.target.value)} autoComplete="off" />
          </Campo>
          <div className="md:col-span-2">
            <Campo etiqueta="Observaciones" ayuda="Obligatorias para solicitar corrección: los agentes las reciben como instrucción.">
              <textarea rows={3} className={claseCampo} value={observaciones} onChange={(e) => setObservaciones(e.target.value)} />
            </Campo>
          </div>
          {!integridad && <div className="md:col-span-2"><Alerta tono="error" titulo="La bitácora no es íntegra: la firma está bloqueada." /></div>}
          {!listo && !enEscape && (
            <div className="md:col-span-2"><Alerta tono="info" titulo={pendienteFirmaTecnica
              ? "Pendiente de la firma técnica del Analista de TI: el Vo.Bo. procede después de esa firma."
              : "El documento todavía no está listo para firma (los agentes siguen trabajando o ya fue observado)."} /></div>
          )}
          <div className="flex flex-wrap gap-3 md:col-span-2">
            <Boton disabled={!puedeFirmar || enviando || nombre.trim().length < 3 || !clave} onClick={() => decidir("aprobar_y_firmar")}>
              ✓ Aprobar, firmar y descargar Word oficial
            </Boton>
            <Boton variante="peligro" disabled={enviando || nombre.trim().length < 3 || !clave || observaciones.trim().length < 10}
              onClick={() => decidir("solicitar_correccion")}>
              Solicitar corrección
            </Boton>
          </div>
        </div>
      )}
      {error && <div className="mt-4"><Alerta tono="error" titulo="No se registró la decisión">{error}</Alerta></div>}
      {resultado && (
        <div className="mt-4">
          <Alerta tono={resultado.url_descarga ? "exito" : "aviso"} titulo={resultado.url_descarga ? "Firmado" : "Corrección solicitada"}>
            <p className="font-mono text-[11px] break-all">Registro en bitácora: {resultado.hash_bitacora}</p>
            {resultado.hash_firma_director && <p className="font-mono text-[11px] break-all">Hash de firma: {resultado.hash_firma_director}</p>}
          </Alerta>
        </div>
      )}
    </Tarjeta>
  );
}
