"""Modelos de dominio y gobernanza de compras-ti-gobierno."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models, transaction
from pgvector.django import VectorField

DIMENSION_EMBEDDING = 384
HASH_GENESIS = "0" * 64


class AreaTecnica(models.TextChoices):
    CIBERSEGURIDAD = "ciberseguridad", "Ciberseguridad"
    INFRAESTRUCTURA_NUBE = "infraestructura_nube", "Infraestructura y nube"
    DESARROLLO_SOFTWARE = "desarrollo_software", "Desarrollo de software"
    SOPORTE_HARDWARE = "soporte_hardware", "Soporte y hardware"


class CatalogoInsumo(models.Model):
    """Insumo del Catálogo Nacional de Insumos (Guatecompras) aplicable a compras de TI."""

    codigo_insumo = models.CharField(max_length=32, unique=True, db_index=True)
    nombre = models.CharField(max_length=255)
    renglon_presupuestario = models.CharField(max_length=8)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, db_index=True)
    descripcion_tecnica = models.TextField()
    atributos_obligatorios = models.JSONField(default=dict, blank=True)
    embedding = VectorField(dimensions=DIMENSION_EMBEDDING, null=True, blank=True)

    class Meta:
        ordering = ["codigo_insumo"]
        verbose_name = "insumo del catálogo"
        verbose_name_plural = "catálogo de insumos"

    def __str__(self) -> str:
        return f"{self.codigo_insumo} — {self.nombre}"


class DocumentoPrecedenteRAG(models.Model):
    """Especificación o dictamen histórico aprobado que sirve de base para RAG."""

    class TipoDocumento(models.TextChoices):
        ESPECIFICACION = "especificacion", "Especificación técnica"
        DICTAMEN = "dictamen", "Dictamen técnico"

    titulo = models.CharField(max_length=255, unique=True)
    tipo_documento = models.CharField(max_length=20, choices=TipoDocumento.choices, db_index=True)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, db_index=True)
    contenido_markdown = models.TextField()
    metadatos = models.JSONField(default=dict, blank=True)
    embedding = VectorField(dimensions=DIMENSION_EMBEDDING, null=True, blank=True)

    class Meta:
        ordering = ["tipo_documento", "titulo"]
        verbose_name = "documento precedente (RAG)"
        verbose_name_plural = "documentos precedentes (RAG)"

    def __str__(self) -> str:
        return f"[{self.tipo_documento}] {self.titulo}"


class ExpedienteCompra(models.Model):
    """Expediente de una compra de TI desde el oficio de solicitud hasta la firma del Director."""

    class Estado(models.TextChoices):
        RECIBIDO = "RECIBIDO", "Recibido"
        EN_PROCESO_AGENTES = "EN_PROCESO_AGENTES", "En proceso por agentes"
        PENDIENTE_REVISION_DIRECTOR = "PENDIENTE_REVISION_DIRECTOR", "Pendiente de revisión del Director"
        OBSERVADO_POR_DIRECTOR = "OBSERVADO_POR_DIRECTOR", "Observado por el Director"
        APROBADO_Y_FIRMADO = "APROBADO_Y_FIRMADO", "Aprobado y firmado"
        ESCAPE_HUMANO = "ESCAPE_HUMANO", "Escalado a revisión humana (salida de escape)"

    codigo_expediente = models.CharField(max_length=32, unique=True)
    unidad_requirente = models.CharField(max_length=255)
    oficio_solicitud_texto = models.TextField()
    archivo_oficio = models.FileField(upload_to="oficios/%Y/", null=True, blank=True)
    area_tecnica = models.CharField(max_length=32, choices=AreaTecnica.choices, blank=True)
    insumo_asignado = models.ForeignKey(
        CatalogoInsumo, null=True, blank=True, on_delete=models.PROTECT, related_name="expedientes"
    )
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
) -> BitacoraGobernanza:
    """Servicio único para escribir en la bitácora (calcula paso y hashes automáticamente)."""
    registro = BitacoraGobernanza(
        expediente=expediente,
        evaluacion_oferta=evaluacion_oferta,
        paso_numero=0,
        agente_rol=agente_rol,
        fase=fase,
        entrada_resumen=entrada_resumen or {},
        salida_estructurada=salida_estructurada or {},
        modelo_llm=modelo_llm,
        tokens_entrada=tokens_entrada,
        tokens_salida=tokens_salida,
        latencia_ms=latencia_ms,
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
