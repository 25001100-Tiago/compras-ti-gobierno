"""Modelos de dominio y gobernanza de compras-ti-gobierno."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from pgvector.django import VectorField

DIMENSION_EMBEDDING = 384
HASH_GENESIS = "0" * 64


class AreaTecnica(models.TextChoices):
    CIBERSEGURIDAD = "ciberseguridad", "Ciberseguridad"
    INFRAESTRUCTURA_NUBE = "infraestructura_nube", "Infraestructura y nube"
    DESARROLLO_SOFTWARE = "desarrollo_software", "Desarrollo de software"
    SOPORTE_HARDWARE = "soporte_hardware", "Soporte y hardware"


class CategoriaCompra(models.TextChoices):
    """Categoría de la compra: determina si el código de insumo es obligatorio (regla condicional v2)."""

    EQUIPO_COMPUTO = "equipo_computo", "Equipo de cómputo"
    ACCESORIOS = "accesorios", "Accesorios"
    SOFTWARE_LICENCIAS = "software_licencias", "Software y licencias"
    DESARROLLO_SERVICIOS = "desarrollo_servicios", "Desarrollo y servicios"


CATEGORIAS_CODIGO_OPCIONAL = frozenset({CategoriaCompra.SOFTWARE_LICENCIAS, CategoriaCompra.DESARROLLO_SERVICIOS})


def codigo_insumo_obligatorio(categoria: str | None) -> bool:
    """Hardware (equipo de cómputo, accesorios) ⇒ obligatorio; software y servicios ⇒ opcional.

    Una categoría vacía o desconocida se trata como obligatoria (criterio conservador: es preferible
    exigir el código que omitirlo por error).
    """
    return (categoria or "") not in CATEGORIAS_CODIGO_OPCIONAL


# =========================================================================== RBAC (v2)
class Rol(models.Model):
    """Rol del sistema con su lista de permisos (códigos ``recurso.accion``)."""

    codigo = models.CharField(max_length=32, unique=True)
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    permisos = models.JSONField(default=list, blank=True)
    es_sistema = models.BooleanField(default=False, help_text="Rol base: no se elimina ni cambia sus permisos.")
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "roles"
        ordering = ["codigo"]
        verbose_name = "rol"
        verbose_name_plural = "roles"

    def __str__(self) -> str:
        return self.codigo


class Usuario(models.Model):
    """Usuario de la API (autenticación JWT). Independiente de ``auth.User`` (que solo usa el admin)."""

    username = models.CharField(max_length=64, unique=True)
    nombre_completo = models.CharField(max_length=255)
    email = models.EmailField(blank=True)
    password = models.CharField(max_length=128)
    rol = models.ForeignKey(Rol, on_delete=models.PROTECT, related_name="usuarios")
    activo = models.BooleanField(default=True, db_index=True)
    ultimo_acceso = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "usuarios"
        ordering = ["username"]
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"

    def __str__(self) -> str:
        return self.username

    def set_password(self, crudo: str) -> None:
        self.password = make_password(crudo)

    def check_password(self, crudo: str) -> bool:
        return bool(self.password) and check_password(crudo, self.password)

    def tiene_permiso(self, *permisos: str) -> bool:
        """True si el rol concede al menos uno de los permisos indicados."""
        concedidos = set(self.rol.permisos or [])
        return any(p in concedidos for p in permisos)


class CatalogoInsumo(models.Model):
    """Insumo del Catálogo Nacional de Insumos (Guatecompras) aplicable a compras de TI."""

    codigo_insumo = models.CharField(max_length=32, unique=True, db_index=True)
    nombre = models.CharField(max_length=255)
    renglon_presupuestario = models.CharField(max_length=8)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, db_index=True)
    categoria_compra = models.CharField(max_length=32, choices=CategoriaCompra.choices, blank=True, db_index=True)
    descripcion_tecnica = models.TextField()
    atributos_obligatorios = models.JSONField(default=dict, blank=True)
    activo = models.BooleanField(default=True, db_index=True, help_text="Baja lógica: no se ofrece en búsquedas.")
    embedding = VectorField(dimensions=DIMENSION_EMBEDDING, null=True, blank=True)

    class Meta:
        ordering = ["codigo_insumo"]
        verbose_name = "insumo del catálogo"
        verbose_name_plural = "catálogo de insumos"

    def __str__(self) -> str:
        return f"{self.codigo_insumo} — {self.nombre}"


class DocumentoPrecedenteRAG(models.Model):
    """Documento de la base de conocimiento RAG (v2): normativa, plantillas o guías técnicas.

    El texto completo se fragmenta en :class:`FragmentoDocumentoRAG` (los vectores del índice). ``embedding``
    conserva el vector del documento completo para el ranking por documento de ``consultar_plantillas_rag``.
    Solo los documentos ``activo`` con ``estado_indexacion = indexado`` se recuperan.
    """

    class TipoDocumento(models.TextChoices):
        NORMATIVA = "normativa", "Normativa"
        PLANTILLA_ESPECIFICACION = "plantilla_especificacion", "Plantilla / precedente de especificación técnica"
        PLANTILLA_DICTAMEN = "plantilla_dictamen", "Plantilla / precedente de dictamen técnico"
        GUIA_TECNICA = "guia_tecnica", "Guía técnica"

    class EstadoIndexacion(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de indexar"
        INDEXADO = "indexado", "Indexado"
        ERROR = "error", "Error de indexación"
        PURGADO = "purgado", "Vectores purgados (baja)"

    titulo = models.CharField(max_length=255, unique=True)
    tipo_documento = models.CharField(max_length=32, choices=TipoDocumento.choices, db_index=True)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, blank=True, db_index=True)
    version = models.CharField(max_length=32, default="1.0")
    nombre_archivo = models.CharField(max_length=255, blank=True)
    archivo = models.FileField(upload_to="rag/%Y/", null=True, blank=True)
    contenido_markdown = models.TextField()
    metadatos = models.JSONField(default=dict, blank=True)
    embedding = VectorField(dimensions=DIMENSION_EMBEDDING, null=True, blank=True)
    estado_indexacion = models.CharField(max_length=16, choices=EstadoIndexacion.choices,
                                         default=EstadoIndexacion.PENDIENTE, db_index=True)
    activo = models.BooleanField(default=True, db_index=True)
    creado_por = models.ForeignKey(Usuario, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="documentos_rag")
    fecha_carga = models.DateTimeField(default=timezone.now, editable=False)
    fecha_actualizacion = models.DateTimeField(auto_now=True)
    fecha_indexacion = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["tipo_documento", "titulo"]
        verbose_name = "documento RAG"
        verbose_name_plural = "documentos RAG"

    def __str__(self) -> str:
        return f"[{self.tipo_documento}] {self.titulo}"


class FragmentoDocumentoRAG(models.Model):
    """Fragmento (chunk) indexado de un documento RAG: un vector del índice con sus metadatos."""

    documento = models.ForeignKey(DocumentoPrecedenteRAG, on_delete=models.CASCADE, related_name="fragmentos")
    numero = models.PositiveIntegerField()
    pagina = models.PositiveIntegerField(null=True, blank=True)
    contenido = models.TextField()
    # Copia desnormalizada para filtrar sin JOIN y auditar el índice: documento_id, tipo_documento, …
    metadatos = models.JSONField(default=dict, blank=True)
    embedding = VectorField(dimensions=DIMENSION_EMBEDDING)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["documento", "numero"]
        constraints = [models.UniqueConstraint(fields=["documento", "numero"], name="fragmento_rag_unico")]
        verbose_name = "fragmento RAG"
        verbose_name_plural = "fragmentos RAG (índice vectorial)"

    def __str__(self) -> str:
        return f"{self.documento_id}#{self.numero}"


class ExpedienteCompra(models.Model):
    """Expediente de una compra de TI desde el oficio de solicitud hasta la firma del Director."""

    class Estado(models.TextChoices):
        RECIBIDO = "RECIBIDO", "Recibido"
        EN_PROCESO_AGENTES = "EN_PROCESO_AGENTES", "En proceso por agentes"
        PENDIENTE_REVISION_DIRECTOR = "PENDIENTE_REVISION_DIRECTOR", "Pendiente de revisión del Director"
        OBSERVADO_POR_DIRECTOR = "OBSERVADO_POR_DIRECTOR", "Observado por el Director"
        APROBADO_Y_FIRMADO = "APROBADO_Y_FIRMADO", "Aprobado y firmado"
        ESCAPE_HUMANO = "ESCAPE_HUMANO", "Escalado a revisión humana (salida de escape)"
        # v2 — flujo Firma técnica (analista_ti) → Visto Bueno (directordti)
        PENDIENTE_VISTO_BUENO = "pendiente_visto_bueno", "Firmado por analista, pendiente de Vo.Bo. del Director"
        APROBADO = "aprobado", "Aprobado con Vo.Bo. del Director"
        EN_REVISION = "en_revision", "Devuelto por el Director con observaciones"

    codigo_expediente = models.CharField(max_length=32, unique=True)
    unidad_requirente = models.CharField(max_length=255)
    oficio_solicitud_texto = models.TextField()
    archivo_oficio = models.FileField(upload_to="oficios/%Y/", null=True, blank=True)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, blank=True)
    categoria_compra = models.CharField(max_length=32, choices=CategoriaCompra.choices, blank=True)
    insumo_asignado = models.ForeignKey(
        CatalogoInsumo, null=True, blank=True, on_delete=models.PROTECT, related_name="expedientes"
    )
    creado_por = models.ForeignKey(
        Usuario, null=True, blank=True, on_delete=models.PROTECT, related_name="expedientes_creados"
    )
    # Firma técnica del analista de TI
    firmado_por = models.ForeignKey(
        Usuario, null=True, blank=True, on_delete=models.PROTECT, related_name="expedientes_firmados"
    )
    fecha_firma = models.DateTimeField(null=True, blank=True)
    hash_firma = models.CharField(max_length=64, blank=True)
    # Visto Bueno del Director de TI
    visto_bueno_por = models.ForeignKey(
        Usuario, null=True, blank=True, on_delete=models.PROTECT, related_name="expedientes_visto_bueno"
    )
    fecha_visto_bueno = models.DateTimeField(null=True, blank=True)
    observaciones_visto_bueno = models.TextField(blank=True)
    borrador_especificacion_json = models.JSONField(default=dict, blank=True)
    auditoria_antisesgo_aprobada = models.BooleanField(default=False)
    observaciones_antisesgo = models.JSONField(default=list, blank=True)
    salida_de_escape_activa = models.BooleanField(default=False)
    motivo_salida_escape = models.TextField(blank=True)
    estado = models.CharField(max_length=32, choices=Estado.choices, default=Estado.RECIBIDO, db_index=True)
    aprobado_por_director = models.BooleanField(default=False)
    fecha_firma_director = models.DateTimeField(null=True, blank=True)
    hash_firma_director = models.CharField(max_length=64, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-creado_en"]
        verbose_name = "expediente de compra"
        verbose_name_plural = "expedientes de compra"

    def __str__(self) -> str:
        return f"{self.codigo_expediente} ({self.get_estado_display()})"

    @property
    def codigo_insumo_obligatorio(self) -> bool:
        return codigo_insumo_obligatorio(self.categoria_compra)


class JustificacionTecnica(models.Model):
    """Anexo de Justificación Técnica de marcas/modelos mencionados en el oficio inicial (v2).

    El oficio SÍ puede nombrar una marca ("licencias Microsoft 365 E5"); en lugar de rechazarlo, el grafo abre
    este subflujo: se documenta el motivo técnico/operativo (compatibilidad, continuidad, estandarización) y la
    traducción de cada marca a ``requisitos_neutrales`` (características funcionales y de interoperabilidad).
    La marca vive SOLO en este anexo: la especificación final y el dictamen permanecen 100 % libres de marcas.

    Cada cambio se sella en ``BitacoraGobernanza`` (fase ``justificacion_tecnica``) con ``hash_contenido``;
    :func:`verificar_sello_justificacion` exige que el último sello coincida con el contenido vigente.
    """

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de documentar el motivo técnico"
        PROPUESTA = "propuesta", "Propuesta por el agente, pendiente de revisión humana"
        DOCUMENTADA = "documentada", "Documentada por un humano, pendiente de aprobación"
        APROBADA = "aprobada", "Aprobada"

    class CategoriaMotivo(models.TextChoices):
        COMPATIBILIDAD = "compatibilidad", "Compatibilidad / integración con la plataforma existente"
        CONTINUIDAD_OPERATIVA = "continuidad_operativa", "Continuidad operativa"
        ESTANDARIZACION_SEGURIDAD = "estandarizacion_seguridad", "Estandarización de seguridad"
        OTRO = "otro", "Otro motivo técnico"

    expediente = models.OneToOneField(ExpedienteCompra, on_delete=models.PROTECT, related_name="justificacion_tecnica")
    marcas_detectadas = models.JSONField(default=list, blank=True,
                                         help_text="[{marca, fragmento}] detectadas en el oficio inicial.")
    motivo_tecnico = models.TextField(blank=True)
    categoria_motivo = models.CharField(max_length=32, choices=CategoriaMotivo.choices, blank=True)
    requisitos_neutrales = models.JSONField(default=list, blank=True,
                                            help_text="[{marca, requisito_funcional}] sin marcas.")
    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    propuesta_por_agente = models.BooleanField(default=False)
    actualizado_por = models.ForeignKey(Usuario, null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="justificaciones_editadas")
    aprobado_por = models.ForeignKey(Usuario, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="justificaciones_aprobadas")
    fecha_aprobacion = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "justificación técnica de marcas"
        verbose_name_plural = "justificaciones técnicas de marcas"

    def __str__(self) -> str:
        return f"{self.expediente_id} ({self.estado})"

    def contenido_sellable(self) -> dict[str, Any]:
        return {"expediente_id": self.expediente_id, "marcas_detectadas": self.marcas_detectadas,
                "motivo_tecnico": self.motivo_tecnico, "categoria_motivo": self.categoria_motivo,
                "requisitos_neutrales": self.requisitos_neutrales, "estado": self.estado,
                "aprobado_por_id": self.aprobado_por_id, "version": self.version}

    def hash_contenido(self) -> str:
        return hashlib.sha256(_json_canonico(self.contenido_sellable()).encode("utf-8")).hexdigest()

    def equivalencias(self) -> dict[str, str]:
        """``{marca en minúsculas: requisito funcional neutral}`` para traducir menciones de la marca."""
        return {str(r.get("marca", "")).strip().lower(): str(r.get("requisito_funcional", "")).strip()
                for r in self.requisitos_neutrales or [] if r.get("marca") and r.get("requisito_funcional")}


class EvaluacionOferta(models.Model):
    """Evaluación técnica de la oferta de un proveedor dentro de un expediente."""

    class Dictamen(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        SI_CUMPLE = "SI_CUMPLE", "SÍ CUMPLE"
        NO_CUMPLE = "NO_CUMPLE", "NO CUMPLE"

    CALIFICACIONES_ITEM = ("CUMPLE", "SUPERA_VALIDO", "NO_CUMPLE")
    CAMPOS_ITEM = (
        "requisito",
        "especificacion_minima",
        "ofertado_por_proveedor",
        "pagina_evidencia",
        "calificacion_item",
        "justificacion",
    )

    expediente = models.ForeignKey(ExpedienteCompra, on_delete=models.CASCADE, related_name="ofertas")
    nombre_proveedor = models.CharField(max_length=255)
    nit_proveedor = models.CharField(max_length=20)
    monto_ofertado_gtq = models.DecimalField(max_digits=14, decimal_places=2)
    archivo_oferta = models.FileField(upload_to="ofertas/%Y/", null=True, blank=True)
    texto_oferta_extraido = models.TextField(blank=True)
    matriz_evaluacion_json = models.JSONField(default=list, blank=True)
    dictamen_binario = models.CharField(
        max_length=12, choices=Dictamen.choices, default=Dictamen.PENDIENTE, db_index=True
    )
    salida_de_escape_activa = models.BooleanField(default=False)
    motivo_salida_escape = models.TextField(blank=True)
    aprobado_por_director = models.BooleanField(default=False)
    hash_dictamen_final = models.CharField(max_length=64, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expediente", "nombre_proveedor"]
        verbose_name = "evaluación de oferta"
        verbose_name_plural = "evaluaciones de ofertas"

    def __str__(self) -> str:
        return f"{self.nombre_proveedor} → {self.get_dictamen_binario_display()}"

    # --- Reglas de negocio ---
    def validar_matriz(self) -> None:
        if not isinstance(self.matriz_evaluacion_json, list):
            raise ValidationError("matriz_evaluacion_json debe ser una lista de requisitos.")
        for i, item in enumerate(self.matriz_evaluacion_json, start=1):
            if not isinstance(item, dict):
                raise ValidationError(f"Ítem {i} de la matriz no es un objeto.")
            faltantes = [c for c in self.CAMPOS_ITEM if c not in item]
            if faltantes:
                raise ValidationError(f"Ítem {i} sin campos obligatorios: {', '.join(faltantes)}.")
            if item["calificacion_item"] not in self.CALIFICACIONES_ITEM:
                raise ValidationError(
                    f"Ítem {i}: calificación '{item['calificacion_item']}' inválida; "
                    f"use {', '.join(self.CALIFICACIONES_ITEM)}."
                )

    def calcular_dictamen(self) -> str:
        """Regla binaria: un NO_CUMPLE ⇒ NO_CUMPLE; todos CUMPLE/SUPERA_VALIDO ⇒ SI_CUMPLE.

        Con salida de escape activa o matriz vacía, el dictamen queda PENDIENTE (decide un humano).
        """
        if self.salida_de_escape_activa or not self.matriz_evaluacion_json:
            return self.Dictamen.PENDIENTE
        calificaciones = {item["calificacion_item"] for item in self.matriz_evaluacion_json}
        if "NO_CUMPLE" in calificaciones:
            return self.Dictamen.NO_CUMPLE
        return self.Dictamen.SI_CUMPLE

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.validar_matriz()
        self.dictamen_binario = self.calcular_dictamen()
        super().save(*args, **kwargs)


def _json_canonico(valor: Any) -> str:
    return json.dumps(valor, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def calcular_hash_bitacora(hash_previo: str, expediente_id: int, agente_rol: str, salida: Any) -> str:
    material = f"{hash_previo}{expediente_id}{agente_rol}{_json_canonico(salida)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class BitacoraGobernanza(models.Model):
    """Registro append-only de cada paso de agente, encadenado con SHA-256 por expediente."""

    expediente = models.ForeignKey(ExpedienteCompra, on_delete=models.PROTECT, related_name="bitacora")
    evaluacion_oferta = models.ForeignKey(
        EvaluacionOferta, null=True, blank=True, on_delete=models.PROTECT, related_name="bitacora"
    )
    paso_numero = models.PositiveIntegerField()
    agente_rol = models.CharField(max_length=64)
    fase = models.CharField(max_length=64)
    entrada_resumen = models.JSONField(default=dict, blank=True)
    salida_estructurada = models.JSONField(default=dict, blank=True)
    modelo_llm = models.CharField(max_length=128, blank=True)
    tokens_entrada = models.IntegerField(default=0)
    tokens_salida = models.IntegerField(default=0)
    latencia_ms = models.IntegerField(default=0)
    # Actor humano (v2: firma técnica, visto bueno…). Se duplica en salida_estructurada['actor_humano'] para
    # que quede cubierto por el hash; la verificación exige que ambas copias coincidan.
    usuario = models.ForeignKey(Usuario, null=True, blank=True, on_delete=models.PROTECT, related_name="bitacora")
    rol_usuario = models.CharField(max_length=32, blank=True)
    accion = models.CharField(max_length=64, blank=True)
    hash_previo = models.CharField(max_length=64)
    hash_actual = models.CharField(max_length=64, unique=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expediente", "paso_numero"]
        constraints = [
            models.UniqueConstraint(fields=["expediente", "paso_numero"], name="bitacora_paso_unico"),
        ]
        verbose_name = "registro de bitácora"
        verbose_name_plural = "bitácora de gobernanza"

    def __str__(self) -> str:
        return f"{self.expediente_id}#{self.paso_numero} {self.agente_rol} {self.hash_actual[:12]}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.pk is not None:
            raise ValidationError("La bitácora es append-only: los registros no se modifican.")
        with transaction.atomic():
            # Bloquea el expediente para serializar escrituras concurrentes en su cadena.
            ExpedienteCompra.objects.select_for_update().filter(pk=self.expediente_id).first()
            ultimo = (
                BitacoraGobernanza.objects.filter(expediente_id=self.expediente_id)
                .order_by("-paso_numero")
                .first()
            )
            self.hash_previo = ultimo.hash_actual if ultimo else HASH_GENESIS
            self.paso_numero = (ultimo.paso_numero + 1) if ultimo else 1
            self.hash_actual = calcular_hash_bitacora(
                self.hash_previo, self.expediente_id, self.agente_rol, self.salida_estructurada
            )
            super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any):  # noqa: D401
        raise ValidationError("La bitácora es append-only: los registros no se eliminan.")

    @classmethod
    def verificar_integridad_expediente(cls, expediente_id: int) -> bool:
        """True si la cadena de hashes del expediente está intacta y los dictámenes sellados coinciden.

        Comprueba:
        1. Encadenamiento ``hash_previo`` ↔ ``hash_actual`` del registro anterior (génesis = 64 ceros).
        2. Que cada ``hash_actual`` se recalcula idéntico a partir del contenido almacenado.
        3. Que toda ``EvaluacionOferta`` con ``hash_dictamen_final`` apunte a un registro de la cadena
           cuyo ``salida_estructurada['dictamen_binario']`` coincida con el dictamen vigente en BD.
        4. Que las columnas de actor humano (``usuario``, ``rol_usuario``, ``accion``) coincidan con la
           copia sellada en ``salida_estructurada['actor_humano']``.
        """
        registros = list(cls.objects.filter(expediente_id=expediente_id).order_by("paso_numero", "id"))
        hash_esperado_previo = HASH_GENESIS
        por_hash: dict[str, BitacoraGobernanza] = {}
        for reg in registros:
            if reg.hash_previo != hash_esperado_previo:
                return False
            recalculado = calcular_hash_bitacora(
                reg.hash_previo, reg.expediente_id, reg.agente_rol, reg.salida_estructurada
            )
            if recalculado != reg.hash_actual:
                return False
            actor = (reg.salida_estructurada or {}).get("actor_humano")
            if actor is not None or reg.usuario_id is not None or reg.rol_usuario or reg.accion:
                actor = actor if isinstance(actor, dict) else {}
                if (actor.get("usuario_id"), actor.get("rol") or "", actor.get("accion") or "") != (
                        reg.usuario_id, reg.rol_usuario, reg.accion):
                    return False
            por_hash[reg.hash_actual] = reg
            hash_esperado_previo = reg.hash_actual

        ofertas_selladas = EvaluacionOferta.objects.filter(expediente_id=expediente_id).exclude(
            hash_dictamen_final=""
        )
        for oferta in ofertas_selladas:
            reg = por_hash.get(oferta.hash_dictamen_final)
            if reg is None:
                return False
            if reg.salida_estructurada.get("dictamen_binario") != oferta.dictamen_binario:
                return False
        return True


def registrar_paso_bitacora(
    expediente: ExpedienteCompra,
    *,
    agente_rol: str,
    fase: str,
    entrada_resumen: dict | None = None,
    salida_estructurada: dict | None = None,
    modelo_llm: str = "",
    tokens_entrada: int = 0,
    tokens_salida: int = 0,
    latencia_ms: int = 0,
    evaluacion_oferta: EvaluacionOferta | None = None,
    usuario: Usuario | None = None,
    accion: str = "",
) -> BitacoraGobernanza:
    """Servicio único para escribir en la bitácora (calcula paso y hashes automáticamente).

    Con ``usuario`` (acción humana), su id, username, rol y la ``accion`` se sellan dentro de
    ``salida_estructurada['actor_humano']`` —y por tanto en el hash SHA-256— y se copian a columnas
    consultables. La fórmula del hash no cambia.
    """
    salida = dict(salida_estructurada or {})
    rol_usuario = ""
    if usuario is not None:
        rol_usuario = usuario.rol.codigo
        salida["actor_humano"] = {"usuario_id": usuario.pk, "username": usuario.username,
                                  "nombre_completo": usuario.nombre_completo, "rol": rol_usuario,
                                  "accion": accion}
    registro = BitacoraGobernanza(
        expediente=expediente,
        evaluacion_oferta=evaluacion_oferta,
        paso_numero=0,
        agente_rol=agente_rol,
        fase=fase,
        entrada_resumen=entrada_resumen or {},
        salida_estructurada=salida,
        modelo_llm=modelo_llm,
        tokens_entrada=tokens_entrada,
        tokens_salida=tokens_salida,
        latencia_ms=latencia_ms,
        usuario=usuario,
        rol_usuario=rol_usuario,
        accion=accion if usuario is not None else "",
    )
    registro.save()
    return registro


def sellar_dictamen(oferta: EvaluacionOferta, *, agente_rol: str = "agente_dictaminador", modelo_llm: str = "") -> BitacoraGobernanza:
    """Registra el dictamen vigente de la oferta en bitácora y guarda su hash en la oferta."""
    registro = registrar_paso_bitacora(
        oferta.expediente,
        agente_rol=agente_rol,
        fase="dictamen",
        entrada_resumen={"oferta_id": oferta.pk, "proveedor": oferta.nombre_proveedor},
        salida_estructurada={
            "oferta_id": oferta.pk,
            "nit_proveedor": oferta.nit_proveedor,
            "dictamen_binario": oferta.dictamen_binario,
            "matriz_evaluacion": oferta.matriz_evaluacion_json,
        },
        modelo_llm=modelo_llm,
        evaluacion_oferta=oferta,
    )
    EvaluacionOferta.objects.filter(pk=oferta.pk).update(hash_dictamen_final=registro.hash_actual)
    oferta.hash_dictamen_final = registro.hash_actual
    return registro


# =========================================================================== justificación técnica (v2)
FASE_JUSTIFICACION = "justificacion_tecnica"


def sellar_justificacion(justificacion: JustificacionTecnica, *, agente_rol: str, accion: str,
                         usuario: Usuario | None = None, modelo_llm: str = "humano",
                         extra: dict | None = None) -> BitacoraGobernanza:
    """Sella en bitácora el contenido vigente del anexo (copia íntegra + ``hash_contenido``)."""
    return registrar_paso_bitacora(
        justificacion.expediente, agente_rol=agente_rol, fase=FASE_JUSTIFICACION,
        entrada_resumen={"justificacion_id": justificacion.pk, "accion": accion},
        salida_estructurada={"accion": accion, "anexo": "justificacion_tecnica",
                             "justificacion_tecnica": justificacion.contenido_sellable(),
                             "hash_contenido": justificacion.hash_contenido(), **(extra or {})},
        modelo_llm=modelo_llm, usuario=usuario, accion=accion,
    )


def registro_sello_justificacion(justificacion: JustificacionTecnica) -> BitacoraGobernanza | None:
    return (BitacoraGobernanza.objects.filter(expediente_id=justificacion.expediente_id, fase=FASE_JUSTIFICACION)
            .order_by("-paso_numero").first())


def verificar_sello_justificacion(justificacion: JustificacionTecnica) -> bool:
    """True si el último sello del anexo en bitácora corresponde exactamente al contenido vigente y la cadena
    de hashes del expediente es íntegra (un cambio sin sellar, o un sello alterado, lo invalida)."""
    registro = registro_sello_justificacion(justificacion)
    return (registro is not None
            and (registro.salida_estructurada or {}).get("hash_contenido") == justificacion.hash_contenido()
            and BitacoraGobernanza.verificar_integridad_expediente(justificacion.expediente_id))


def motivo_justificacion_no_aprobada(expediente: ExpedienteCompra) -> str | None:
    """Motivo por el que el anexo de justificación impide firmar/aprobar; None si no aplica o está en regla."""
    justificacion = JustificacionTecnica.objects.filter(expediente=expediente).first()
    if justificacion is None:
        return None
    if justificacion.estado != JustificacionTecnica.Estado.APROBADA:
        return (f"El oficio menciona marcas/modelos y su Justificación Técnica está en "
                f"'{justificacion.get_estado_display()}': debe aprobarse antes de firmar.")
    if not verificar_sello_justificacion(justificacion):
        return "La Justificación Técnica no coincide con su sello en la bitácora."
    return None


# =========================================================================== firma técnica (v2)
def hash_borrador_especificacion(expediente: ExpedienteCompra) -> str:
    return hashlib.sha256(json.dumps(expediente.borrador_especificacion_json or {}, sort_keys=True,
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def motivo_sin_firma_tecnica(expediente: ExpedienteCompra, *, exigir_borrador_vigente: bool = True) -> str | None:
    """Motivo por el que la especificación NO tiene una firma técnica válida del ``analista_ti``; None si la tiene.

    Válida = campos de firma presentes, estado ``pendiente_visto_bueno``, registro ``firma_tecnica`` del rol
    ``analista_ti`` en bitácora con el mismo ``hash_firma`` y (opcionalmente) el borrador sin cambios.
    """
    if not expediente.firmado_por_id or not expediente.hash_firma:
        return "La aprobación requiere la firma técnica previa del rol 'analista_ti'."
    if expediente.estado != ExpedienteCompra.Estado.PENDIENTE_VISTO_BUENO:
        return (f"El expediente está en '{expediente.get_estado_display()}': la aprobación solo procede en "
                "'pendiente_visto_bueno'.")
    firma = (BitacoraGobernanza.objects.filter(expediente=expediente, fase="firma_tecnica")
             .order_by("-paso_numero").first())
    if (firma is None or firma.salida_estructurada.get("hash_firma") != expediente.hash_firma
            or firma.rol_usuario != "analista_ti" or firma.usuario_id != expediente.firmado_por_id):
        return "La firma técnica no consta en la bitácora."
    if exigir_borrador_vigente and firma.salida_estructurada.get("hash_borrador") != hash_borrador_especificacion(expediente):
        return "La especificación cambió después de la firma técnica: debe firmarse de nuevo."
    return None
