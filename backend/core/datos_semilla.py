"""Datos semilla realistas para el laboratorio.

IMPORTANTE: los ``codigo_insumo`` y renglones presupuestarios son **ilustrativos** y siguen la
estructura del Catálogo de Insumos de Guatecompras y del Manual de Clasificaciones Presupuestarias
del MINFIN, pero deben validarse contra las fuentes oficiales antes de usarse en un proceso real.

Diseño clave: cada perfil de equipo de cómputo tiene su **propio código** (estación de desarrollo,
laptop ejecutiva, escritorio administrativo, etc.) para erradicar la práctica de asignar el mismo
código genérico a todos los equipos.
"""
from __future__ import annotations

INSUMOS: list[dict] = [
    # ------------------------------------------------------------------ soporte_hardware
    {
        "codigo_insumo": "70001",
        "nombre": "Estación de trabajo para desarrollo de software",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": (
            "Estación de trabajo (workstation) de escritorio de alto rendimiento para programadores, "
            "compilación, contenedores y virtualización local. Procesador de 12 núcleos o más, memoria "
            "RAM de 64 GB, almacenamiento SSD NVMe de 1 TB, tarjeta gráfica dedicada."
        ),
        "atributos_obligatorios": {
            "nucleos_cpu_min": 12, "ram_gb_min": 64, "almacenamiento_ssd_gb_min": 1024,
            "gpu_dedicada": True, "garantia_meses_min": 36, "perfil": "desarrollo",
        },
    },
    {
        "codigo_insumo": "70002",
        "nombre": "Computadora portátil ejecutiva liviana",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": (
            "Laptop / computadora portátil ultraliviana para directores y personal ejecutivo en movilidad. "
            "Peso máximo 1.4 kg, autonomía de batería de 10 horas, 16 GB RAM, SSD 512 GB, pantalla 14 "
            "pulgadas, cámara para videoconferencia y lector biométrico."
        ),
        "atributos_obligatorios": {
            "peso_kg_max": 1.4, "bateria_horas_min": 10, "ram_gb_min": 16,
            "almacenamiento_ssd_gb_min": 512, "garantia_meses_min": 36, "perfil": "ejecutivo",
        },
    },
    {
        "codigo_insumo": "70003",
        "nombre": "Computadora de escritorio administrativa",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": (
            "Computadora de escritorio (desktop) formato compacto para tareas de oficina administrativa: "
            "ofimática, correo y sistemas web. Procesador de 6 núcleos, 16 GB RAM, SSD 512 GB, monitor de "
            "22 pulgadas, teclado y mouse."
        ),
        "atributos_obligatorios": {
            "nucleos_cpu_min": 6, "ram_gb_min": 16, "almacenamiento_ssd_gb_min": 512,
            "garantia_meses_min": 36, "perfil": "administrativo",
        },
    },
    {
        "codigo_insumo": "70004",
        "nombre": "Computadora portátil robusta para soporte técnico de campo",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": (
            "Laptop semirrobusta para técnicos de soporte en sedes departamentales: certificación de "
            "resistencia a caídas y polvo, puerto serial/consola RJ45, 16 GB RAM, SSD 512 GB."
        ),
        "atributos_obligatorios": {
            "ram_gb_min": 16, "almacenamiento_ssd_gb_min": 512, "resistencia_caidas": True,
            "puerto_consola": True, "garantia_meses_min": 36, "perfil": "campo",
        },
    },
    {
        "codigo_insumo": "70005",
        "nombre": "Computadora todo en uno para atención al público",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": (
            "Equipo todo en uno (all-in-one) con pantalla integrada de 23.8 pulgadas para ventanillas de "
            "atención al ciudadano; 8 GB RAM, SSD 256 GB, cámara integrada."
        ),
        "atributos_obligatorios": {
            "pantalla_pulgadas_min": 23.8, "ram_gb_min": 8, "almacenamiento_ssd_gb_min": 256,
            "garantia_meses_min": 36, "perfil": "atencion_publico",
        },
    },
    {
        "codigo_insumo": "70006",
        "nombre": "Monitor LED de 24 pulgadas",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": "Monitor LED IPS de 24 pulgadas, resolución 1920x1080, entradas HDMI y DisplayPort, base ajustable.",
        "atributos_obligatorios": {"pulgadas_min": 24, "resolucion_min": "1920x1080", "garantia_meses_min": 36},
    },
    {
        "codigo_insumo": "70007",
        "nombre": "Impresora multifuncional láser monocromática de red",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": "Impresora multifuncional láser monocromática: imprime, copia y escanea; 40 ppm; dúplex; red Ethernet.",
        "atributos_obligatorios": {"ppm_min": 40, "duplex": True, "red_ethernet": True, "garantia_meses_min": 12},
    },
    {
        "codigo_insumo": "70008",
        "nombre": "Sistema de alimentación ininterrumpida (UPS) en línea de 3 kVA",
        "renglon_presupuestario": "328",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": "UPS de doble conversión en línea de 3 kVA para rack, tarjeta de gestión de red y autonomía de 10 minutos a plena carga.",
        "atributos_obligatorios": {"capacidad_kva_min": 3, "autonomia_min": 10, "tarjeta_red": True, "garantia_meses_min": 24},
    },
    {
        "codigo_insumo": "70009",
        "nombre": "Servicio de mantenimiento preventivo y correctivo de equipo de cómputo",
        "renglon_presupuestario": "168",
        "area_tecnica": "soporte_hardware",
        "descripcion_tecnica": "Servicio anual de mantenimiento preventivo y correctivo de computadoras, impresoras y periféricos con tiempos de respuesta acordados (SLA).",
        "atributos_obligatorios": {"visitas_preventivas_anuales_min": 2, "tiempo_respuesta_horas_max": 8},
    },
    # ------------------------------------------------------------------ infraestructura_nube
    {
        "codigo_insumo": "71001",
        "nombre": "Servidor tipo rack 2U para virtualización",
        "renglon_presupuestario": "328",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": (
            "Servidor rack 2U de doble procesador para virtualización del centro de datos: 32 núcleos "
            "físicos totales, 256 GB RAM ECC, 4 discos SSD de 1.92 TB, fuentes redundantes, 4 puertos 10 GbE "
            "y controladora de administración remota."
        ),
        "atributos_obligatorios": {
            "nucleos_cpu_min": 32, "ram_gb_min": 256, "fuentes_redundantes": True,
            "puertos_10gbe_min": 4, "garantia_meses_min": 60,
        },
    },
    {
        "codigo_insumo": "71002",
        "nombre": "Sistema de almacenamiento empresarial (SAN/NAS) all-flash",
        "renglon_presupuestario": "328",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": "Arreglo de almacenamiento all-flash con doble controladora, 50 TB útiles, protocolos iSCSI/NFS/SMB, snapshots y replicación.",
        "atributos_obligatorios": {"capacidad_util_tb_min": 50, "doble_controladora": True, "garantia_meses_min": 60},
    },
    {
        "codigo_insumo": "71003",
        "nombre": "Switch core capa 3 con PoE+",
        "renglon_presupuestario": "328",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": (
            "Switch de núcleo (core) capa 3 apilable de 48 puertos 1/10 GbE con PoE+, 4 uplinks de 40 GbE, "
            "enrutamiento OSPF/BGP, fuentes redundantes y capacidad de conmutación de 1.28 Tbps."
        ),
        "atributos_obligatorios": {
            "puertos_min": 48, "poe_plus": True, "uplinks_40gbe_min": 4,
            "conmutacion_tbps_min": 1.28, "garantia_meses_min": 60,
        },
    },
    {
        "codigo_insumo": "71004",
        "nombre": "Switch de acceso de 48 puertos PoE",
        "renglon_presupuestario": "328",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": "Switch de acceso capa 2 administrable de 48 puertos Gigabit PoE y 4 uplinks SFP+ de 10 GbE para pisos de oficina.",
        "atributos_obligatorios": {"puertos_min": 48, "poe": True, "uplinks_10gbe_min": 4, "garantia_meses_min": 36},
    },
    {
        "codigo_insumo": "71005",
        "nombre": "Punto de acceso inalámbrico Wi-Fi 6",
        "renglon_presupuestario": "328",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": "Access point inalámbrico Wi-Fi 6 (802.11ax) de doble banda, MU-MIMO 4x4, administración centralizada.",
        "atributos_obligatorios": {"estandar": "802.11ax", "mimo": "4x4", "garantia_meses_min": 36},
    },
    {
        "codigo_insumo": "71006",
        "nombre": "Servicio de nube pública IaaS (máquinas virtuales)",
        "renglon_presupuestario": "199",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": "Servicio de infraestructura en la nube (IaaS) por suscripción: máquinas virtuales, almacenamiento en bloque y red, con disponibilidad (SLA) de 99.9 % y región con latencia baja hacia Guatemala.",
        "atributos_obligatorios": {"sla_disponibilidad_pct_min": 99.9, "vcpu_min": 64, "ram_gb_min": 256},
    },
    {
        "codigo_insumo": "71007",
        "nombre": "Servicio de respaldo y recuperación en la nube",
        "renglon_presupuestario": "199",
        "area_tecnica": "infraestructura_nube",
        "descripcion_tecnica": "Servicio de respaldo (backup as a service) con cifrado, retención de 90 días, copias inmutables y RPO de 24 horas.",
        "atributos_obligatorios": {"retencion_dias_min": 90, "rpo_horas_max": 24, "cifrado": True},
    },
    # ------------------------------------------------------------------ ciberseguridad
    {
        "codigo_insumo": "72001",
        "nombre": "Firewall UTM de nueva generación",
        "renglon_presupuestario": "328",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": (
            "Firewall perimetral de nueva generación (NGFW/UTM) con prevención de intrusiones (IPS), "
            "filtrado web, antimalware, VPN SSL/IPsec, throughput de inspección de amenazas de 5 Gbps, "
            "alta disponibilidad y licenciamiento de seguridad por 3 años."
        ),
        "atributos_obligatorios": {
            "throughput_amenazas_gbps_min": 5, "vpn_ipsec": True, "ips": True,
            "alta_disponibilidad": True, "licencia_anios_min": 3,
        },
    },
    {
        "codigo_insumo": "72002",
        "nombre": "Licenciamiento de protección de endpoints (EDR)",
        "renglon_presupuestario": "158",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": "Licencias de antivirus de nueva generación con detección y respuesta en endpoints (EDR) para estaciones y servidores, consola centralizada en la nube.",
        "atributos_obligatorios": {"licencias_min": 500, "edr": True, "vigencia_meses_min": 12},
    },
    {
        "codigo_insumo": "72003",
        "nombre": "Servicio de monitoreo de seguridad gestionado (SOC) 24x7",
        "renglon_presupuestario": "199",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": "Servicio de centro de operaciones de seguridad (SOC) 24x7 con SIEM, correlación de eventos y tiempo de notificación de incidentes críticos de 30 minutos.",
        "atributos_obligatorios": {"cobertura": "24x7", "notificacion_critica_min_max": 30},
    },
    {
        "codigo_insumo": "72004",
        "nombre": "Certificado digital SSL/TLS comodín (wildcard) OV",
        "renglon_presupuestario": "158",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": "Certificado SSL/TLS de validación de organización (OV) tipo comodín para dominios institucionales, vigencia de 12 meses.",
        "atributos_obligatorios": {"tipo_validacion": "OV", "comodin": True, "vigencia_meses_min": 12},
    },
    {
        "codigo_insumo": "72005",
        "nombre": "Llave de seguridad de autenticación multifactor FIDO2",
        "renglon_presupuestario": "328",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": "Token físico USB/NFC compatible con FIDO2/WebAuthn y U2F para autenticación multifactor de usuarios privilegiados.",
        "atributos_obligatorios": {"fido2": True, "nfc": True},
    },
    {
        "codigo_insumo": "72006",
        "nombre": "Servicio de pruebas de penetración y análisis de vulnerabilidades",
        "renglon_presupuestario": "189",
        "area_tecnica": "ciberseguridad",
        "descripcion_tecnica": "Servicio profesional de pentesting de aplicaciones web e infraestructura externa con informe ejecutivo, técnico y retest.",
        "atributos_obligatorios": {"retest": True, "certificacion_equipo": "OSCP o equivalente"},
    },
    # ------------------------------------------------------------------ desarrollo_software
    {
        "codigo_insumo": "73001",
        "nombre": "Licenciamiento de suite ofimática y colaboración en la nube",
        "renglon_presupuestario": "158",
        "area_tecnica": "desarrollo_software",
        "descripcion_tecnica": "Suscripción anual de suite ofimática (procesador de texto, hoja de cálculo, presentaciones), correo y almacenamiento colaborativo en la nube por usuario.",
        "atributos_obligatorios": {"usuarios_min": 300, "almacenamiento_gb_usuario_min": 100, "vigencia_meses_min": 12},
    },
    {
        "codigo_insumo": "73002",
        "nombre": "Licenciamiento de sistema operativo para servidores",
        "renglon_presupuestario": "158",
        "area_tecnica": "desarrollo_software",
        "descripcion_tecnica": "Licencias de sistema operativo de servidor con soporte del fabricante y actualizaciones de seguridad por núcleo físico.",
        "atributos_obligatorios": {"nucleos_licenciados_min": 32, "soporte_meses_min": 36},
    },
    {
        "codigo_insumo": "73003",
        "nombre": "Servicio de desarrollo de software a la medida",
        "renglon_presupuestario": "189",
        "area_tecnica": "desarrollo_software",
        "descripcion_tecnica": "Servicio de análisis, diseño, desarrollo, pruebas y puesta en producción de sistemas de información web, con transferencia de código fuente y garantía de 6 meses.",
        "atributos_obligatorios": {"entrega_codigo_fuente": True, "garantia_meses_min": 6, "metodologia": "ágil"},
    },
    {
        "codigo_insumo": "73004",
        "nombre": "Licenciamiento de plataforma de orquestación de contenedores",
        "renglon_presupuestario": "158",
        "area_tecnica": "desarrollo_software",
        "descripcion_tecnica": "Suscripción empresarial de plataforma de contenedores basada en Kubernetes con soporte 24x7 y registro privado de imágenes.",
        "atributos_obligatorios": {"nucleos_min": 64, "soporte": "24x7", "vigencia_meses_min": 12},
    },
]

# Categoría de compra de cada insumo semilla (v2: regla condicional del código de insumo).
# equipo_computo / accesorios ⇒ código obligatorio; software_licencias / desarrollo_servicios ⇒ opcional.
CATEGORIA_POR_CODIGO: dict[str, str] = {
    "70001": "equipo_computo", "70002": "equipo_computo", "70003": "equipo_computo", "70004": "equipo_computo",
    "70005": "equipo_computo", "70006": "accesorios", "70007": "equipo_computo", "70008": "equipo_computo",
    "70009": "desarrollo_servicios",
    "71001": "equipo_computo", "71002": "equipo_computo", "71003": "equipo_computo", "71004": "equipo_computo",
    "71005": "equipo_computo", "71006": "desarrollo_servicios", "71007": "desarrollo_servicios",
    "72001": "equipo_computo", "72002": "software_licencias", "72003": "desarrollo_servicios",
    "72004": "software_licencias", "72005": "accesorios", "72006": "desarrollo_servicios",
    "73001": "software_licencias", "73002": "software_licencias", "73003": "desarrollo_servicios",
    "73004": "software_licencias",
}
# Respaldo para insumos sin categoría explícita (p. ej. dados de alta antes de v2).
CATEGORIA_POR_AREA: dict[str, str] = {
    "soporte_hardware": "equipo_computo", "infraestructura_nube": "equipo_computo",
    "ciberseguridad": "equipo_computo", "desarrollo_software": "desarrollo_servicios",
}
for _insumo in INSUMOS:
    _insumo["categoria_compra"] = CATEGORIA_POR_CODIGO.get(_insumo["codigo_insumo"]) or CATEGORIA_POR_AREA[_insumo["area_tecnica"]]


PRECEDENTES: list[dict] = [
    # ---------------------------------------------------------- 4 especificaciones sin marcas
    {
        "titulo": "ET-2025-014 Estaciones de trabajo para la Unidad de Desarrollo",
        "tipo_documento": "plantilla_especificacion",
        "area_tecnica": "soporte_hardware",
        "metadatos": {"anio": 2025, "codigo_insumo": "70001", "aprobado_por_director": True},
        "contenido_markdown": """# Especificación Técnica ET-2025-014
**Bien:** Estación de trabajo para desarrollo de software — Código de insumo 70001 — Renglón 328

| Característica | Especificación mínima |
|---|---|
| Procesador | 12 núcleos físicos, 64 bits, frecuencia turbo ≥ 4.5 GHz |
| Memoria RAM | 64 GB DDR5 ampliable a 128 GB |
| Almacenamiento | SSD NVMe de 1 TB |
| Gráficos | Tarjeta gráfica dedicada con 8 GB de memoria |
| Conectividad | Ethernet 1 GbE, Wi-Fi 6, 2 puertos USB-C |
| Sistema operativo | Licencia de sistema operativo de 64 bits preinstalada |

**Garantía:** 36 meses en sitio, partes y mano de obra.
**SLA:** atención en 8 horas hábiles; reemplazo de disco sin devolución del medio (retención de datos).
""",
    },
    {
        "titulo": "ET-2025-021 Firewall perimetral de nueva generación",
        "tipo_documento": "plantilla_especificacion",
        "area_tecnica": "ciberseguridad",
        "metadatos": {"anio": 2025, "codigo_insumo": "72001", "aprobado_por_director": True},
        "contenido_markdown": """# Especificación Técnica ET-2025-021
**Bien:** Firewall UTM de nueva generación — Código de insumo 72001 — Renglón 328

| Característica | Especificación mínima |
|---|---|
| Throughput de inspección de amenazas | 5 Gbps |
| Throughput VPN IPsec | 4 Gbps |
| Sesiones concurrentes | 2,000,000 |
| Funciones | IPS, filtrado web, antimalware, control de aplicaciones, VPN SSL/IPsec |
| Alta disponibilidad | Par activo-pasivo |
| Licenciamiento | Servicios de seguridad por 36 meses |

**Garantía:** 36 meses con reemplazo de hardware al siguiente día hábil.
**SLA:** soporte del fabricante 24x7; tiempo de respuesta crítica ≤ 4 horas.
""",
    },
    {
        "titulo": "ET-2025-030 Switch core capa 3 para centro de datos",
        "tipo_documento": "plantilla_especificacion",
        "area_tecnica": "infraestructura_nube",
        "metadatos": {"anio": 2025, "codigo_insumo": "71003", "aprobado_por_director": True},
        "contenido_markdown": """# Especificación Técnica ET-2025-030
**Bien:** Switch core capa 3 con PoE+ — Código de insumo 71003 — Renglón 328

| Característica | Especificación mínima |
|---|---|
| Puertos | 48 puertos 1/10 GbE con PoE+ |
| Uplinks | 4 puertos 40 GbE QSFP+ |
| Capacidad de conmutación | 1.28 Tbps |
| Enrutamiento | OSPF, BGP, VRRP |
| Energía | Fuentes redundantes intercambiables en caliente |

**Garantía:** 60 meses. **SLA:** reemplazo de equipo en 24 horas.
""",
    },
    {
        "titulo": "ET-2025-042 Servicio de desarrollo del sistema de expedientes",
        "tipo_documento": "plantilla_especificacion",
        "area_tecnica": "desarrollo_software",
        "metadatos": {"anio": 2025, "codigo_insumo": "73003", "aprobado_por_director": True},
        "contenido_markdown": """# Especificación Técnica ET-2025-042
**Servicio:** Desarrollo de software a la medida — Código de insumo 73003 — Renglón 189

| Requisito | Especificación mínima |
|---|---|
| Metodología | Ágil con entregas cada 2 semanas |
| Equipo | 1 líder técnico con 5 años de experiencia, 3 desarrolladores, 1 QA |
| Entregables | Código fuente en repositorio institucional, manuales, pruebas automatizadas ≥ 70 % de cobertura |
| Seguridad | Cumplimiento de OWASP ASVS nivel 2 |

**Garantía:** 6 meses posteriores a la puesta en producción.
**SLA:** corrección de defectos críticos en 24 horas.
""",
    },
    # ---------------------------------------------------------- 4 dictámenes técnicos
    {
        "titulo": "DT-2025-014-A Dictamen oferta estaciones de trabajo (producto superior)",
        "tipo_documento": "plantilla_dictamen",
        "area_tecnica": "soporte_hardware",
        "metadatos": {"anio": 2025, "dictamen": "SI_CUMPLE", "regla_producto_superior": True},
        "contenido_markdown": """# Dictamen Técnico DT-2025-014-A
**Expediente:** ET-2025-014 — **Proveedor:** Proveedor A, S.A.

| Requisito | Mínimo | Ofertado | Pág. | Calificación |
|---|---|---|---|---|
| Memoria RAM | 64 GB | 128 GB | 4 | SUPERA_VALIDO |
| Núcleos | 12 | 16 | 4 | SUPERA_VALIDO |
| Almacenamiento | SSD 1 TB | SSD NVMe 2 TB | 5 | SUPERA_VALIDO |
| Garantía | 36 meses | 36 meses | 9 | CUMPLE |

**Justificación:** las características ofertadas superan el mínimo sin afectar compatibilidad ni costo
de operación; se aplica la regla de producto superior.
**Dictamen: SÍ CUMPLE**
""",
    },
    {
        "titulo": "DT-2025-021-B Dictamen oferta firewall (throughput superior)",
        "tipo_documento": "plantilla_dictamen",
        "area_tecnica": "ciberseguridad",
        "metadatos": {"anio": 2025, "dictamen": "SI_CUMPLE", "regla_producto_superior": True},
        "contenido_markdown": """# Dictamen Técnico DT-2025-021-B
**Expediente:** ET-2025-021 — **Proveedor:** Proveedor B, S.A.

| Requisito | Mínimo | Ofertado | Pág. | Calificación |
|---|---|---|---|---|
| Throughput de amenazas | 5 Gbps | 8 Gbps | 3 | SUPERA_VALIDO |
| VPN IPsec | 4 Gbps | 6.5 Gbps | 3 | SUPERA_VALIDO |
| Licenciamiento | 36 meses | 36 meses | 7 | CUMPLE |
| Alta disponibilidad | Activo-pasivo | Activo-activo | 5 | SUPERA_VALIDO |

**Dictamen: SÍ CUMPLE**
""",
    },
    {
        "titulo": "DT-2025-030-C Dictamen oferta switch core (no cumple uplinks)",
        "tipo_documento": "plantilla_dictamen",
        "area_tecnica": "infraestructura_nube",
        "metadatos": {"anio": 2025, "dictamen": "NO_CUMPLE", "regla_producto_superior": False},
        "contenido_markdown": """# Dictamen Técnico DT-2025-030-C
**Expediente:** ET-2025-030 — **Proveedor:** Proveedor C, S.A.

| Requisito | Mínimo | Ofertado | Pág. | Calificación |
|---|---|---|---|---|
| Puertos PoE+ | 48 | 48 | 2 | CUMPLE |
| Uplinks 40 GbE | 4 | 2 | 2 | NO_CUMPLE |
| Conmutación | 1.28 Tbps | 1.28 Tbps | 3 | CUMPLE |

**Justificación:** la oferta presenta 2 uplinks de 40 GbE, inferior al mínimo de 4 requerido.
**Dictamen: NO CUMPLE**
""",
    },
    {
        "titulo": "DT-2025-042-D Dictamen oferta desarrollo de software (equipo superior)",
        "tipo_documento": "plantilla_dictamen",
        "area_tecnica": "desarrollo_software",
        "metadatos": {"anio": 2025, "dictamen": "SI_CUMPLE", "regla_producto_superior": True},
        "contenido_markdown": """# Dictamen Técnico DT-2025-042-D
**Expediente:** ET-2025-042 — **Proveedor:** Proveedor D, S.A.

| Requisito | Mínimo | Ofertado | Pág. | Calificación |
|---|---|---|---|---|
| Experiencia líder técnico | 5 años | 8 años | 11 | SUPERA_VALIDO |
| Desarrolladores | 3 | 4 | 12 | SUPERA_VALIDO |
| Cobertura de pruebas | 70 % | 80 % | 14 | SUPERA_VALIDO |
| Garantía | 6 meses | 6 meses | 20 | CUMPLE |

**Dictamen: SÍ CUMPLE**
""",
    },
]
