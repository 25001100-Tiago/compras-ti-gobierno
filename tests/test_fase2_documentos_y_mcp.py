"""Fase 2 — extracción documental, exportación .docx y herramientas MCP deterministas."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import docx
import pymupdf as fitz
import pytest
from pydantic import ValidationError as PydanticValidationError

from core.models import EvaluacionOferta, ExpedienteCompra, registrar_paso_bitacora, sellar_dictamen
from documentos.exportador import (
    DocumentoConMarcasError,
    dictamen_desde_oferta,
    generar_dictamen_docx,
    generar_especificacion_docx,
)
from documentos.extractor import docling_disponible, extraer_documento
from mcp_server import herramientas

TABLA_OFERTA = [
    ["Característica", "Ofertado"],
    ["Memoria RAM", "128 GB DDR5"],
    ["Procesador", "16 núcleos"],
    ["Almacenamiento", "SSD NVMe 2 TB"],
]


# =========================================================================== fixtures documentos
@pytest.fixture
def pdf_oferta(tmp_path):
    """PDF de 2 páginas: portada en la pág. 1 y tabla técnica con bordes en la pág. 2."""
    ruta = tmp_path / "oferta_proveedor.pdf"
    pdf = fitz.open()
    p1 = pdf.new_page()
    p1.insert_text((72, 80), "OFERTA TECNICA - Proveedor A, S.A.", fontsize=18)
    p1.insert_text((72, 120), "Ofrecemos estaciones de trabajo nuevas con garantia de 36 meses.", fontsize=10)
    p1.insert_text((72, 135), "NIT 9876543-2. Monto total: Q 245,000.50", fontsize=10)
    p2 = pdf.new_page()
    p2.insert_text((72, 60), "Especificaciones del equipo ofertado", fontsize=10)
    x0, y0, anchos, alto = 72, 80, [200, 200], 22
    for i, fila in enumerate(TABLA_OFERTA):
        y = y0 + i * alto
        x = x0
        for ancho, texto in zip(anchos, fila):
            p2.draw_rect(fitz.Rect(x, y, x + ancho, y + alto), color=(0, 0, 0), width=0.8)
            p2.insert_text((x + 4, y + 15), texto, fontsize=10)
            x += ancho
    pdf.save(ruta)
    pdf.close()
    return ruta


@pytest.fixture
def docx_oficio(tmp_path):
    """DOCX con encabezado y texto en la pág. 1, salto de página y tabla técnica en la pág. 2."""
    ruta = tmp_path / "oficio_requerimiento.docx"
    d = docx.Document()
    d.add_heading("Oficio DTI-2026-001", level=1)
    d.add_paragraph("La Unidad de Desarrollo solicita 10 estaciones de trabajo para programadores.")
    d.add_page_break()
    d.add_heading("Requerimientos mínimos", level=2)
    tabla = d.add_table(rows=0, cols=2)
    for fila in [["Característica", "Mínimo"], ["Memoria RAM", "64 GB"], ["Procesador", "12 núcleos"],
                 ["Notas", "Valor con | barra"]]:
        celdas = tabla.add_row().cells
        celdas[0].text, celdas[1].text = fila
    d.save(ruta)
    return ruta


# =========================================================================== extractor
def test_extractor_pdf_conserva_tabla_markdown_y_pagina(pdf_oferta):
    resultado = extraer_documento(pdf_oferta, motor="pymupdf")
    assert resultado.motor == "pymupdf"
    assert resultado.total_paginas == 2
    assert len(resultado.tablas) == 1
    tabla = resultado.tablas[0]
    assert tabla.pagina == 2
    lineas = tabla.contenido.splitlines()
    assert lineas[0] == "| Característica | Ofertado |"
    assert lineas[1] == "|---|---|"
    assert "| Memoria RAM | 128 GB DDR5 |" in lineas
    assert "| Almacenamiento | SSD NVMe 2 TB |" in lineas
    # El texto de la tabla no se duplica como párrafo suelto.
    assert not any(s.tipo == "texto" and "128 GB DDR5" in s.contenido for s in resultado.secciones)
    assert resultado.paginas_con("128 GB") == [2]
    assert resultado.paginas_con("9876543-2") == [1]
    encabezados = [s for s in resultado.secciones if s.tipo == "encabezado"]
    assert encabezados and encabezados[0].pagina == 1 and "OFERTA TECNICA" in encabezados[0].contenido
    md = resultado.markdown()
    assert "<!-- pagina 1 -->" in md and "<!-- pagina 2 -->" in md
    assert md.index("<!-- pagina 2 -->") < md.index("| Memoria RAM |")


def test_extractor_docx_conserva_tabla_y_pagina(docx_oficio):
    resultado = extraer_documento(docx_oficio, motor="python-docx")
    assert resultado.motor == "python-docx"
    assert resultado.total_paginas == 2
    assert resultado.secciones[0].contenido == "# Oficio DTI-2026-001"
    assert resultado.secciones[0].pagina == 1
    tabla = resultado.tablas[0]
    assert tabla.pagina == 2
    assert "| Memoria RAM | 64 GB |" in tabla.contenido
    assert "| Notas | Valor con \\| barra |" in tabla.contenido  # las barras se escapan
    assert resultado.paginas_con("Requerimientos mínimos") == [2]


def test_extractor_auto_usa_fallback_si_no_hay_docling(docx_oficio, pdf_oferta):
    esperado_pdf = "docling" if docling_disponible() else "pymupdf"
    esperado_docx = "docling" if docling_disponible() else "python-docx"
    assert extraer_documento(pdf_oferta).motor == esperado_pdf
    assert extraer_documento(docx_oficio).motor == esperado_docx


def test_extractor_rechaza_formatos_no_soportados(tmp_path):
    archivo = tmp_path / "oferta.txt"
    archivo.write_text("hola")
    with pytest.raises(ValueError):
        extraer_documento(archivo)
    with pytest.raises(FileNotFoundError):
        extraer_documento(tmp_path / "no_existe.pdf")
    if not docling_disponible():
        pdf_vacio = tmp_path / "vacio.pdf"
        pdf_vacio.write_bytes(b"")
        with pytest.raises(RuntimeError):
            extraer_documento(pdf_vacio, motor="docling")


# =========================================================================== exportador
def _espec_valida(**cambios):
    datos = {
        "codigo_expediente": "DTI-2026-001",
        "titulo": "Estaciones de trabajo para la Unidad de Desarrollo",
        "unidad_requirente": "Unidad de Desarrollo de Software",
        "codigo_insumo": "70001",
        "nombre_insumo": "Estación de trabajo para desarrollo de software",
        "renglon_presupuestario": "328",
        "cantidad": 10,
        "caracteristicas": [
            {"caracteristica": "Procesador", "especificacion_minima": "12 núcleos físicos, arquitectura x86-64"},
            {"caracteristica": "Memoria RAM", "especificacion_minima": "64 GB DDR5"},
            {"caracteristica": "Almacenamiento", "especificacion_minima": "SSD NVMe de 1 TB"},
        ],
        "garantia": "36 meses en sitio, partes y mano de obra.",
        "slas": ["Atención de fallas en 8 horas hábiles", "Reemplazo de disco sin devolución del medio"],
        "condiciones_entrega": "Entrega en 45 días calendario en la sede central.",
        "hash_bitacora": "a" * 64,
    }
    datos.update(cambios)
    return datos


def _texto_docx(ruta) -> tuple[str, list[list[list[str]]]]:
    d = docx.Document(str(ruta))
    texto = "\n".join(p.text for p in d.paragraphs)
    tablas = [[[c.text for c in fila.cells] for fila in t.rows] for t in d.tables]
    return texto, tablas


def test_exporta_especificacion_docx(tmp_path):
    ruta = generar_especificacion_docx(_espec_valida(), tmp_path / "ET-DTI-2026-001.docx")
    assert ruta.exists() and ruta.stat().st_size > 0
    texto, tablas = _texto_docx(ruta)
    assert "ESPECIFICACIÓN TÉCNICA" in texto
    assert "BORRADOR" in texto  # aún no aprobada por el Director
    assert "70001" in texto and "328" in texto
    assert "36 meses en sitio" in texto
    assert "Atención de fallas en 8 horas hábiles" in texto
    assert "a" * 64 in texto
    assert tablas[0][0] == ["No.", "Característica", "Especificación mínima"]
    assert ["2", "Memoria RAM", "64 GB DDR5"] in tablas[0]


def test_especificacion_aprobada_no_lleva_borrador(tmp_path):
    ruta = generar_especificacion_docx(_espec_valida(aprobado_por_director=True), tmp_path / "et.docx")
    texto, _ = _texto_docx(ruta)
    assert "BORRADOR" not in texto and "APROBADO POR EL DIRECTOR" in texto


def test_especificacion_con_marca_no_se_exporta(tmp_path):
    datos = _espec_valida()
    datos["caracteristicas"][0]["especificacion_minima"] = "Intel Core i9 de 14.ª generación"
    with pytest.raises(DocumentoConMarcasError) as error:
        generar_especificacion_docx(datos, tmp_path / "et.docx")
    assert error.value.hallazgos[0]["marca"] == "Intel"
    assert not (tmp_path / "et.docx").exists()


def _matriz():
    return [
        {"requisito": "Memoria RAM", "especificacion_minima": "64 GB", "ofertado_por_proveedor": "128 GB",
         "pagina_evidencia": 2, "calificacion_item": "SUPERA_VALIDO", "justificacion": "Producto superior"},
        {"requisito": "Garantía", "especificacion_minima": "36 meses", "ofertado_por_proveedor": "36 meses",
         "pagina_evidencia": 1, "calificacion_item": "CUMPLE", "justificacion": "Igual al mínimo"},
    ]


def test_exporta_dictamen_docx_y_es_legible_por_el_extractor(tmp_path):
    ruta = generar_dictamen_docx({
        "codigo_expediente": "DTI-2026-001", "nombre_proveedor": "Proveedor A, S.A.",
        "nit_proveedor": "9876543-2", "monto_ofertado_gtq": "245000.50", "matriz": _matriz(),
        "dictamen_binario": "SI_CUMPLE", "hash_bitacora": "b" * 64, "integridad_verificada": True,
    }, tmp_path / "DT.docx")
    texto, tablas = _texto_docx(ruta)
    assert "DICTAMEN: SÍ CUMPLE" in texto
    assert "b" * 64 in texto
    assert "Q 245,000.50" in texto
    assert "Firma y sello" in texto
    assert tablas[0][0][:6] == ["No.", "Requisito", "Especificación mínima", "Ofertado", "Pág.", "Calificación"]
    assert tablas[0][1][5] == "SUPERA (VÁLIDO)"
    # Ida y vuelta: el extractor recupera la tabla del dictamen en Markdown.
    extraido = extraer_documento(ruta, motor="python-docx")
    assert "| 1 | Memoria RAM | 64 GB | 128 GB | 2 | SUPERA (VÁLIDO) | Producto superior |" in extraido.tablas[0].contenido


def test_dictamen_incoherente_con_matriz_es_rechazado(tmp_path):
    with pytest.raises(PydanticValidationError):
        generar_dictamen_docx({
            "codigo_expediente": "X", "nombre_proveedor": "P", "nit_proveedor": "1", "monto_ofertado_gtq": 1,
            "matriz": [{**_matriz()[0], "calificacion_item": "NO_CUMPLE"}],
            "dictamen_binario": "SI_CUMPLE", "hash_bitacora": "c" * 64,
        }, tmp_path / "x.docx")


@pytest.mark.django_db
def test_dictamen_desde_oferta_sellada(tmp_path):
    exp = ExpedienteCompra.objects.create(codigo_expediente="DTI-2026-002", unidad_requirente="DTI",
                                          oficio_solicitud_texto="...")
    oferta = EvaluacionOferta.objects.create(expediente=exp, nombre_proveedor="Proveedor A", nit_proveedor="1",
                                             monto_ofertado_gtq=Decimal("10.00"), matriz_evaluacion_json=_matriz())
    with pytest.raises(ValueError):
        dictamen_desde_oferta(oferta, tmp_path / "sin_sellar.docx")
    registrar_paso_bitacora(exp, agente_rol="agente_evaluador", fase="evaluacion", salida_estructurada={"ok": 1})
    registro = sellar_dictamen(oferta)
    ruta = dictamen_desde_oferta(oferta, tmp_path / "dt.docx")
    texto, _ = _texto_docx(ruta)
    assert registro.hash_actual in texto
    assert "Integridad de la bitácora verificada: SÍ" in texto


# =========================================================================== MCP: buscar_codigo_insumo
@pytest.mark.django_db
@pytest.mark.parametrize("descripcion, area, codigo", [
    ("estación de trabajo para programadores con 64 GB de RAM para compilar y virtualizar", "soporte_hardware", "70001"),
    ("laptop liviana para el director con batería de larga duración", "soporte_hardware", "70002"),
    ("computadora de escritorio para personal administrativo de oficina", "soporte_hardware", "70003"),
    ("laptop resistente a caídas para técnicos de soporte en sedes departamentales", "soporte_hardware", "70004"),
    ("servidor rack para virtualización del centro de datos", "infraestructura_nube", "71001"),
    ("switch core capa 3 con PoE", "infraestructura_nube", "71003"),
    ("firewall perimetral de nueva generación con IPS y VPN", "ciberseguridad", "72001"),
    ("licencias de antivirus con EDR para estaciones y servidores", "ciberseguridad", "72002"),
    ("desarrollo de un sistema web a la medida", "desarrollo_software", "73003"),
])
def test_buscar_codigo_insumo_asigna_codigo_exacto(semilla, descripcion, area, codigo):
    resultado = herramientas.buscar_codigo_insumo(descripcion, area)
    assert resultado["candidatos"][0]["codigo_insumo"] == codigo, resultado["candidatos"][:3]
    assert resultado["codigo_recomendado"] == codigo
    assert resultado["requiere_revision_humana"] is False
    codigos = [c["codigo_insumo"] for c in resultado["candidatos"]]
    assert len(codigos) == len(set(codigos))  # sin duplicados
    assert all(c["area_tecnica"] == area for c in resultado["candidatos"])


@pytest.mark.django_db
def test_buscar_codigo_insumo_perfiles_de_computo_no_comparten_codigo(semilla):
    consultas = [
        "estación de trabajo para desarrolladores de software",
        "computadora portátil ejecutiva liviana",
        "computadora de escritorio administrativa",
    ]
    codigos = {herramientas.buscar_codigo_insumo(c, "soporte_hardware")["codigo_recomendado"] for c in consultas}
    assert len(codigos) == 3 and None not in codigos


@pytest.mark.django_db
def test_buscar_codigo_insumo_escapa_ante_entradas_invalidas_o_sin_coincidencia(semilla):
    assert herramientas.buscar_codigo_insumo("laptop", "marketing")["error"]
    assert herramientas.buscar_codigo_insumo("   ", "soporte_hardware")["requiere_revision_humana"] is True
    sin_coincidencia = herramientas.buscar_codigo_insumo("qwerty zxcvb asdfg", "soporte_hardware")
    assert sin_coincidencia["codigo_recomendado"] is None
    assert sin_coincidencia["requiere_revision_humana"] is True and sin_coincidencia["motivo"]


# =========================================================================== MCP: auditar_sesgo_y_marcas
def test_auditar_detecta_marcas_plazos_y_contradicciones():
    espec = {
        "caracteristicas": [
            {"caracteristica": "Procesador", "especificacion_minima": "Intel Core i7 o superior"},
            {"caracteristica": "Sistema operativo", "especificacion_minima": "Windows 11 Pro"},
            {"caracteristica": "Red", "especificacion_minima": "Compatible con switches Cisco Catalyst"},
            {"caracteristica": "Memoria RAM", "especificacion_minima": "16 GB"},
            {"caracteristica": "Memoria RAM", "especificacion_minima": "32 GB"},
        ],
        "condiciones_entrega": "Entrega inmediata; instalación en 24 horas.",
        "slas": ["Disponibilidad del 100 %"],
        "estado": "Equipo nuevo; se aceptan equipos reacondicionados.",
        "atributos": {"ram_gb_min": 32, "ram_gb_max": 16},
    }
    r = herramientas.auditar_sesgo_y_marcas(json.dumps(espec, ensure_ascii=False))
    assert r["aprobado"] is False
    marcas = {h["marca"] for h in r["hallazgos"] if h["tipo"] == "marca"}
    assert {"Intel", "Microsoft", "Cisco"} <= marcas
    plazos = [h["fragmento"].lower() for h in r["hallazgos"] if h["tipo"] == "plazo_irrealizable"]
    assert any("inmediata" in p for p in plazos)
    assert any("24 horas" in p for p in plazos)
    assert any("100" in p for p in plazos)
    contradicciones = [h for h in r["hallazgos"] if h["tipo"] == "contradiccion"]
    assert len(contradicciones) == 3  # RAM duplicada, nuevo vs reacondicionado, min > max
    assert all(h["sugerencia"] for h in r["hallazgos"])


def test_auditar_aprueba_especificacion_neutral():
    r = herramientas.auditar_sesgo_y_marcas(json.dumps(_espec_valida(), ensure_ascii=False))
    assert r["aprobado"] is True and r["total_hallazgos"] == 0


def test_auditar_modo_heredado_respeta_excepcion_pero_el_estricto_la_bloquea():
    espec = _espec_valida()
    espec["caracteristicas"].append({"caracteristica": "Integración",
                                     "especificacion_minima": "Compatible con el directorio Microsoft Active Directory existente"})
    sin_justificar = herramientas.auditar_sesgo_y_marcas(json.dumps(espec), permitir_excepciones=True)
    assert sin_justificar["aprobado"] is False
    espec["excepciones_compatibilidad"] = [{
        "marca": "Microsoft",
        "justificacion": "El directorio institucional existente opera sobre esta plataforma; migrarlo no es viable.",
    }]
    justificado = herramientas.auditar_sesgo_y_marcas(json.dumps(espec), permitir_excepciones=True)
    assert justificado["aprobado"] is True and justificado["modo"] == "con_excepciones"
    assert justificado["excepciones_aplicadas"][0]["marca"] == "Microsoft"
    # v2 (defecto): documento final 100 % sin marcas, ni siquiera justificadas ni dentro de las excepciones.
    estricto = herramientas.auditar_sesgo_y_marcas(json.dumps(espec))
    assert estricto["aprobado"] is False and estricto["modo"] == "estricto"
    campos = {h["campo"] for h in estricto["hallazgos"] if h["tipo"] == "marca"}
    assert any(c.startswith("$.excepciones_compatibilidad") for c in campos)
    assert any(c.startswith("$.caracteristicas") for c in campos)


def test_auditar_no_confunde_palabras_comunes_con_marcas():
    espec = {"texto": "Se debe hacer la instalación; el canon de arrendamiento y la arquitectura x86-64 "
                      "con aceleración por hardware. Potencia de 3 kVA. Chapa de acero."}
    assert herramientas.auditar_sesgo_y_marcas(json.dumps(espec))["total_hallazgos"] == 0


@pytest.mark.parametrize("texto, marca", [
    # Regresión Fase 5: nombres compuestos separados para evadir la detección.
    ("firewall Forti Gate 200F", "Fortinet"),
    ("portátil Think-Pad T14 o similar", "Lenovo"),
    ("equipo tipo Opti Plex 7010", "Dell"),
    ("UPS Smart-UPS de 3 kVA", "APC"),
    ("tarjeta Ge Force de 8 GB", "NVIDIA"),
])
def test_auditar_detecta_marcas_con_separadores(texto, marca):
    r = herramientas.auditar_sesgo_y_marcas(json.dumps({"caracteristicas": [{"caracteristica": "x", "especificacion_minima": texto}]}))
    assert r["aprobado"] is False
    assert marca in {h["marca"] for h in r["hallazgos"]}


@pytest.mark.parametrize("texto, debe_marcar", [
    # Regresión Fase 5 (evaluación con Claude): un SLA de servicio en horas no es un plazo de entrega irrealizable.
    ("Plazo máximo de atención y reparación en sitio: 8 horas hábiles", False),
    ("Tiempo de respuesta de soporte técnico: 4 horas; reemplazo de partes con instalación en 24 horas", False),
    ("Plazo de entrega de los equipos: 48 horas", True),
    ("Entrega e instalación en 24 horas", True),
])
def test_auditar_distingue_sla_de_plazo_de_entrega(texto, debe_marcar):
    r = herramientas.auditar_sesgo_y_marcas(json.dumps({"slas": [texto]}))
    assert any(h["tipo"] == "plazo_irrealizable" for h in r["hallazgos"]) is debe_marcar


def test_justificacion_nombra_maximo_cuando_menor_es_mejor():
    # Regresión Fase 5: "inferior al mínimo '8 horas'" contradecía un requisito de máximo y el auditor escalaba.
    r = herramientas.verificar_regla_producto_superior("Tiempo de respuesta de soporte técnico: Máximo 8 horas", "24 horas")
    assert r["calificacion_item"] == "NO_CUMPLE" and "máximo permitido" in r["justificacion"]
    r = herramientas.verificar_regla_producto_superior("Memoria RAM: Mínimo 16 GB", "32 GB")
    assert "mínimo exigido" in r["justificacion"]


def test_auditar_json_invalido():
    r = herramientas.auditar_sesgo_y_marcas("{no es json")
    assert r["aprobado"] is False and "JSON inválido" in r["error"]


# =========================================================================== MCP: consultar_plantillas_rag
@pytest.mark.django_db
@pytest.mark.parametrize("area, requerimiento, titulo", [
    ("ciberseguridad", "firewall perimetral con prevención de intrusiones y VPN", "ET-2025-021"),
    ("soporte_hardware", "estaciones de trabajo para programadores", "ET-2025-014"),
    ("infraestructura_nube", "switch de núcleo con uplinks de 40 GbE", "ET-2025-030"),
    ("desarrollo_software", "desarrollo de sistema web con metodología ágil", "ET-2025-042"),
])
def test_consultar_plantillas_rag_recupera_precedente_mas_similar(semilla, area, requerimiento, titulo):
    r = herramientas.consultar_plantillas_rag(area, requerimiento)
    assert r["precedentes"][0]["titulo"].startswith(titulo)
    assert all(p["tipo_documento"] == "plantilla_especificacion" for p in r["precedentes"])
    assert "Especificación mínima" in r["precedentes"][0]["contenido_markdown"]
    assert r["precedentes"][0]["fragmentos_relevantes"]  # v2: fragmentos del índice vectorial


@pytest.mark.django_db
def test_consultar_plantillas_rag_puede_recuperar_dictamenes_y_valida_area(semilla):
    r = herramientas.consultar_plantillas_rag("soporte_hardware", "producto superior RAM", tipo_documento="dictamen")
    assert r["precedentes"][0]["metadatos"]["dictamen"] == "SI_CUMPLE"
    assert herramientas.consultar_plantillas_rag("otra", "x")["error"]


# =========================================================================== MCP: producto superior
@pytest.mark.parametrize("minimo, ofertado, esperado", [
    ("Memoria RAM de 16 GB", "32 GB DDR5", "SUPERA_VALIDO"),
    ("Memoria RAM de 16 GB", "16GB", "CUMPLE"),
    ("Memoria RAM de 16 GB", "8 GB", "NO_CUMPLE"),
    ("Almacenamiento SSD de 512 GB", "SSD NVMe de 1 TB", "SUPERA_VALIDO"),
    ("Almacenamiento de 2 TB", "1,92 TB", "NO_CUMPLE"),
    ("Memoria de 64 GB", "2 x 32 GB", "CUMPLE"),
    ("Procesador de 12 núcleos", "16 núcleos / 24 hilos", "SUPERA_VALIDO"),
    ("Throughput de amenazas de 5 Gbps", "8 Gbps", "SUPERA_VALIDO"),
    ("Throughput de 1 Gbps", "1,000 Mbps", "CUMPLE"),
    ("Throughput de 2 Gbps", "900 Mbps", "NO_CUMPLE"),
    ("SLA de disponibilidad de 99.9 %", "99.95 %", "SUPERA_VALIDO"),
    ("SLA de disponibilidad de 99.9 %", "99.5 %", "NO_CUMPLE"),
    ("Tiempo de respuesta máximo de 8 horas", "4 horas", "SUPERA_VALIDO"),
    # Regresión Fase 5: "soporte" no debe invertir el criterio de un tiempo de respuesta.
    ("Tiempo de respuesta de soporte técnico: máximo 4 horas", "2 horas", "SUPERA_VALIDO"),
    ("Tiempo de respuesta de soporte técnico: máximo 4 horas", "8 horas", "NO_CUMPLE"),
    ("Vigencia del soporte: mínimo 3 años", "5 años", "SUPERA_VALIDO"),
    ("Tiempo de respuesta de 4 horas", "1 día", "NO_CUMPLE"),
    ("Garantía de 36 meses", "5 años", "SUPERA_VALIDO"),
    ("Garantía de 3 años", "24 meses", "NO_CUMPLE"),
    ("Peso máximo de 1.4 kg", "1.2 kg", "SUPERA_VALIDO"),
    ("Peso máximo de 1.4 kg", "1.6 kg", "NO_CUMPLE"),
    ("48 puertos", "48 puertos", "CUMPLE"),
])
def test_verificar_regla_producto_superior(minimo, ofertado, esperado):
    r = herramientas.verificar_regla_producto_superior(minimo, ofertado)
    assert r["calificacion_item"] == esperado, r
    assert r["salida_de_escape"] is False
    assert r["justificacion"]


@pytest.mark.parametrize("minimo, ofertado", [
    ("Memoria RAM de 16 GB", "Según catálogo adjunto"),
    ("Memoria RAM de 16 GB", "3.5 GHz"),
])
def test_producto_superior_activa_salida_de_escape_si_no_puede_comparar(minimo, ofertado):
    r = herramientas.verificar_regla_producto_superior(minimo, ofertado)
    assert r["calificacion_item"] == "REVISION_HUMANA"
    assert r["salida_de_escape"] is True


# =========================================================================== protocolo MCP
@pytest.mark.django_db(transaction=True)
def test_servidor_mcp_expone_4_herramientas_y_responde_por_protocolo():
    from django.core.management import call_command
    from mcp.shared.memory import create_connected_server_and_client_session

    from mcp_server.server import mcp

    call_command("seed_datos_ti", verbosity=0)

    async def escenario():
        async with create_connected_server_and_client_session(mcp._mcp_server) as cliente:
            herramientas_mcp = (await cliente.list_tools()).tools
            resultado = await cliente.call_tool(
                "buscar_codigo_insumo",
                {"descripcion_bien": "laptop liviana para el director", "area_tecnica": "soporte_hardware"},
            )
            superior = await cliente.call_tool(
                "verificar_regla_producto_superior",
                {"requisito_minimo": "16 GB de RAM", "ofertado_proveedor": "32 GB"},
            )
            return herramientas_mcp, resultado, superior

    herramientas_mcp, resultado, superior = asyncio.run(escenario())
    nombres = {t.name for t in herramientas_mcp}
    assert nombres == {"buscar_codigo_insumo", "auditar_sesgo_y_marcas", "consultar_plantillas_rag",
                       "verificar_regla_producto_superior"}
    assert all(t.description and len(t.description) > 80 for t in herramientas_mcp)
    assert resultado.isError is False
    # Salida estructurada (JSON tipado) además del texto, para que los agentes no tengan que parsear.
    assert resultado.structuredContent is not None
    assert resultado.structuredContent["codigo_recomendado"] == "70002"
    assert json.loads(resultado.content[0].text)["codigo_recomendado"] == "70002"
    assert superior.structuredContent["calificacion_item"] == "SUPERA_VALIDO"
