"""Precarga (idempotente) de los datos de la demostración en vivo del pitch.

Carga, a través de la misma API que usa el frontend (permisos, extracción, indexación y eventos Kafka reales):

  a) Una plantilla institucional ``.docx`` ACTIVA en ``/api/rag/documentos`` (``plantilla_especificacion``).
  b) Caso 1 — flujo normal con marca justificada: renovación de 150 licencias Microsoft 365 E5 para integración con
     el tenant institucional vigente y 10 laptops corporativas (abre el subflujo de Justificación Técnica).
  c) Caso 2 — escalamiento: servidores de una marca específica, sin motivo técnico, sin características y sin código
     de insumo. Debe terminar en Salida de Escape (``ESCAPE_HUMANO``): el sistema escala en lugar de inventar.

Es idempotente: si la plantilla o un expediente de demostración ya existen, no se duplican (se informa su estado).
Única excepción: si un expediente de demostración escaló por un fallo TÉCNICO del LLM (proveedor caído o modelo mal
configurado), se conserva —la bitácora es append-only— y el oficio se carga de nuevo como ``DEMO-PITCH-0N-R2``.

Uso (con el stack arriba; el agent-worker procesa los expedientes al recibir el evento):
    docker compose exec backend python scripts/cargar_demo_pitch.py
    docker compose exec backend python scripts/cargar_demo_pitch.py --esperar 300   # espera el resultado de los agentes
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
for _ruta in (str(RAIZ / "backend"), str(RAIZ)):
    if _ruta not in sys.path:
        sys.path.insert(0, _ruta)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

TITULO_PLANTILLA = "Plantilla institucional de Especificación Técnica (demo pitch)"
NOMBRE_PLANTILLA = "plantilla_especificacion_tecnica_demo.docx"

CASO_1 = {
    "codigo_expediente": "DEMO-PITCH-01",
    "unidad_requirente": "Dirección de Tecnologías de la Información",
    "titulo": "Caso 1 · flujo normal con marca justificada",
    "texto_oficio": (
        "Oficio DTI-401-2026. La Dirección de Tecnologías de la Información solicita la renovación de 150 licencias "
        "Microsoft 365 E5 para integración con el tenant institucional vigente y la adquisición de 10 laptops "
        "corporativas:\n"
        "- Licencias: Renovación de 150 licencias Microsoft 365 E5 por 12 meses\n"
        "- Motivo técnico de la marca: el correo, las identidades y los archivos institucionales ya residen en el "
        "tenant institucional vigente; cambiar de plataforma implicaría migrar 150 buzones e identidades y "
        "reconfigurar el inicio de sesión único de los sistemas internos\n"
        "- Interoperabilidad: Continuidad con el directorio de identidades, el correo y el almacenamiento actuales\n"
        "- Seguridad: Autenticación multifactor, cifrado de datos en reposo y protección avanzada contra amenazas\n"
        "- Laptops corporativas: 10 unidades, memoria RAM mínimo 16 GB, almacenamiento mínimo 512 GB SSD, peso "
        "máximo 1.4 kg, autonomía de batería mínima de 10 horas\n"
        "- Garantía de las laptops: Mínimo 3 años en sitio\n"
        "Plazo de entrega de 30 días calendario a partir de la notificación de la orden de compra.\n"
    ),
}
CASO_2 = {
    "codigo_expediente": "DEMO-PITCH-02",
    "unidad_requirente": "Unidad de Infraestructura",
    "titulo": "Caso 2 · escalamiento (Salida de Escape)",
    "texto_oficio": (
        "Oficio DTI-402-2026. La Unidad de Infraestructura solicita la compra de servidores Dell PowerEdge, "
        "únicamente de esa marca y no se aceptan otras. No se cuenta con código de insumo ni con el detalle de "
        "cantidades, capacidades o características; se requiere lo antes posible.\n"
    ),
}


def construir_plantilla_docx() -> bytes:
    """Plantilla institucional con los marcadores que llena ``servicios/generador_plantilla.py``."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    for texto in ("DEPARTAMENTO DE TECNOLOGÍAS DE LA INFORMACIÓN", "ESPECIFICACIÓN TÉCNICA"):
        p = doc.add_heading(texto, level=1)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("Expediente: {{codigo_expediente}}    Fecha de emisión: {{fecha_emision}}")
    doc.add_paragraph("Unidad requirente: {{unidad_requirente}}")
    doc.add_paragraph("Área técnica: {{area_tecnica}}    Categoría de compra: {{categoria_compra}}")
    doc.add_heading("1. Objeto de la adquisición", level=2)
    doc.add_paragraph("{{titulo}}")
    doc.add_paragraph("{{descripcion_bien}}")
    doc.add_paragraph("Cantidad: {{cantidad}} {{unidad_medida}}")
    doc.add_heading("2. Justificación", level=2)
    doc.add_paragraph("{{justificacion}}")
    doc.add_heading("3. Código de insumo", level=2)
    doc.add_paragraph("{{BLOQUE_INSUMO}}")
    doc.add_heading("4. Características técnicas mínimas", level=2)
    doc.add_paragraph("Las características se expresan en términos funcionales y de desempeño, sin marcas ni modelos.")
    doc.add_paragraph("{{TABLA_CARACTERISTICAS}}")
    doc.add_heading("5. Niveles de servicio", level=2)
    doc.add_paragraph("{{SLAS}}")
    doc.add_heading("6. Garantía y condiciones de entrega", level=2)
    doc.add_paragraph("Garantía: {{garantia}}")
    doc.add_paragraph("Condiciones de entrega: {{condiciones_entrega}}")
    doc.add_paragraph("{{ANEXO_JUSTIFICACION}}")
    doc.add_paragraph("{{BLOQUE_FIRMAS}}")
    salida = io.BytesIO()
    doc.save(salida)
    return salida.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--esperar", type=int, default=0, metavar="SEGUNDOS",
                        help="espera hasta SEGUNDOS a que los agentes terminen y muestra el estado final")
    args = parser.parse_args()

    import django

    django.setup()
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.core.management import call_command
    from django.test import Client

    from core.models import BitacoraGobernanza, CatalogoInsumo, DocumentoPrecedenteRAG, ExpedienteCompra, Usuario
    from core.rbac import emitir_token

    if not CatalogoInsumo.objects.exists():
        print("Catálogo vacío: sembrando datos base (seed_datos_ti)…")
        call_command("seed_datos_ti", verbosity=0)

    def cliente(username: str) -> Client:
        usuario = Usuario.objects.select_related("rol").get(username=username)
        return Client(HTTP_AUTHORIZATION=f"Bearer {emitir_token(usuario)['access_token']}", HTTP_HOST="localhost")

    admin, analista = cliente("admin"), cliente("analista_ti")

    # ---------------------------------------------------------------- a) plantilla institucional activa
    existente = DocumentoPrecedenteRAG.objects.filter(
        titulo=TITULO_PLANTILLA, tipo_documento="plantilla_especificacion").order_by("-id").first()
    if existente and existente.activo:
        print(f"[=] Plantilla ya cargada y activa (id {existente.pk}, indexación: {existente.estado_indexacion}).")
    elif existente:
        r = admin.put(f"/api/rag/documentos/{existente.pk}", data="activo=true",
                      content_type="application/x-www-form-urlencoded")
        if r.status_code != 200:
            from core.rag import indexar_documento  # respaldo: reactivar por servicio

            DocumentoPrecedenteRAG.objects.filter(pk=existente.pk).update(activo=True)
            existente.refresh_from_db()
            indexar_documento(existente)
        print(f"[~] Plantilla reactivada (id {existente.pk}).")
    else:
        archivo = SimpleUploadedFile(
            NOMBRE_PLANTILLA, construir_plantilla_docx(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        r = admin.post("/api/rag/documentos", {
            "titulo": TITULO_PLANTILLA, "tipo_documento": "plantilla_especificacion", "version": "1.0",
            "metadatos": json.dumps({"plantilla_institucional": True, "origen": "cargar_demo_pitch"}),
            "archivo": archivo,
        })
        if r.status_code != 201:
            print(f"ERROR al cargar la plantilla: HTTP {r.status_code} {r.content[:400]!r}")
            return 1
        d = r.json()
        print(f"[+] Plantilla cargada (id {d['id']}, activa: {d['activo']}, indexación: {d.get('estado_indexacion')}).")

    # ---------------------------------------------------------------- b) y c) expedientes de demostración
    def vigente(codigo_base: str):
        """Última versión del expediente de demostración (base, luego -R2, -R3…)."""
        return ExpedienteCompra.objects.filter(codigo_expediente__regex=rf"^{codigo_base}(-R\d+)?$").order_by("-id").first()

    codigos: list[str] = []
    for caso in (CASO_1, CASO_2):
        e = vigente(caso["codigo_expediente"])
        codigo = caso["codigo_expediente"]
        if e:
            motivo = e.motivo_salida_escape or ""
            fallo_tecnico = e.salida_de_escape_activa and ("Fallo del modelo" in motivo or "no cumple el contrato" in motivo)
            if not fallo_tecnico:
                print(f"[=] {e.codigo_expediente} ya existe (id {e.pk}, estado {e.estado}) — {caso['titulo']}.")
                codigos.append(e.codigo_expediente)
                continue
            # La bitácora es append-only: un intento que falló por un error técnico del LLM (proveedor caído, modelo
            # mal configurado) no se borra; se conserva y se carga una nueva versión del mismo oficio.
            n = ExpedienteCompra.objects.filter(codigo_expediente__regex=rf"^{codigo}(-R\d+)?$").count() + 1
            print(f"[!] {e.codigo_expediente} escaló por un fallo técnico del LLM; se carga de nuevo como {codigo}-R{n}.")
            codigo = f"{codigo}-R{n}"
        r = analista.post("/api/expedientes", {"codigo_expediente": codigo, "unidad_requirente": caso["unidad_requirente"],
                                               "texto_oficio": caso["texto_oficio"]})
        if r.status_code != 202:
            print(f"ERROR al crear {codigo}: HTTP {r.status_code} {r.content[:400]!r}")
            return 1
        d = r.json()
        codigos.append(codigo)
        print(f"[+] {d['codigo_expediente']} creado (id {d['expediente_id']}, evento Kafka publicado: "
              f"{d['evento_publicado']}) — {caso['titulo']}.")
        if not d["evento_publicado"]:
            print("    Aviso: el evento no se publicó (¿Kafka apagado?); el agent-worker no lo procesará todavía.")

    # ---------------------------------------------------------------- estado (opcionalmente, esperando a los agentes)
    en_curso = {"RECIBIDO", "EN_PROCESO_AGENTES"}
    limite = time.monotonic() + args.esperar
    while True:
        expedientes = list(ExpedienteCompra.objects.filter(codigo_expediente__in=codigos).order_by("codigo_expediente"))
        pasos = {e.pk: BitacoraGobernanza.objects.filter(expediente=e).count() for e in expedientes}
        pendientes = [e for e in expedientes if pasos[e.pk] == 0 or str(e.estado).upper() in en_curso]
        if not pendientes or time.monotonic() >= limite:
            break
        time.sleep(5)
    print()
    for e in expedientes:
        print(f"{e.codigo_expediente}: estado={e.estado} · pasos de bitácora={pasos[e.pk]} · "
              f"salida de escape={'SÍ' if e.salida_de_escape_activa else 'no'} · "
              f"bitácora íntegra={'sí' if BitacoraGobernanza.verificar_integridad_expediente(e.pk) else 'NO'}")
        if e.salida_de_escape_activa and e.motivo_salida_escape:
            print(f"    motivo: {e.motivo_salida_escape[:400]}")
    print("\nFrontend: http://localhost:5173 · usuarios de prueba: admin, analista_ti, directordti, auditor, solicitante")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
