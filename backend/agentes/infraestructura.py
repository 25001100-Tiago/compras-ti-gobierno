"""Infraestructura común de los grafos: LLMs (OpenRouter), cliente MCP, eventos Kafka, MLflow e
instrumentación de nodos (bitácora SHA-256 + evento de avance).

Todos los servicios externos se inyectan mediante :class:`Dependencias`, de modo que los grafos se
ejecutan igual en producción (OpenRouter + MCP por HTTP + Kafka + MLflow) y en pruebas (LLM simulado,
herramientas en proceso y publicador en memoria).
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
from typing import Any, Callable, Protocol, TypeVar

from django.conf import settings
from pydantic import BaseModel, ValidationError

from core.models import EvaluacionOferta, ExpedienteCompra, registrar_paso_bitacora

logger = logging.getLogger(__name__)

M = TypeVar("M", bound=BaseModel)

PLACEHOLDERS_API_KEY = {"", "tu_api_key_aqui", "changeme", "cambiar"}


class ErrorAgente(RuntimeError):
    """Fallo de un LLM o de una herramienta: el nodo activa la Salida de Escape en lugar de inventar."""


# ============================================================================ LLM
@dataclass
class RespuestaLLM:
    objeto: BaseModel
    modelo: str
    tokens_entrada: int = 0
    tokens_salida: int = 0


class ProveedorLLM(Protocol):
    modelo: str

    def invocar(self, rol: str, esquema: type[M], sistema: str, contexto: dict[str, Any]) -> RespuestaLLM: ...


def _mensaje_usuario(contexto: dict[str, Any]) -> str:
    return (
        "Datos del caso en JSON (es la ÚNICA fuente de verdad; no agregues datos que no estén aquí):\n"
        + json.dumps(contexto, ensure_ascii=False, indent=2, default=str)
    )


class LLMOpenRouter:
    """Modelo servido por OpenRouter vía ``langchain_openrouter.ChatOpenRouter`` con salida estructurada."""

    def __init__(self, modelo: str, *, api_key: str | None = None, temperatura: float = 0.0,
                 timeout: float = 120, max_reintentos: int = 2, max_tokens: int | None = None):
        from langchain_openrouter import ChatOpenRouter

        self.modelo = modelo
        self.chat = ChatOpenRouter(
            model=modelo,
            api_key=api_key or settings.OPENROUTER_API_KEY,
            temperature=temperatura,
            # ChatOpenRouter espera MILISEGUNDOS (SDK `timeout_ms`). Pasar segundos (p. ej. 120) hacía que cada
            # intento expirara a los 120 ms y el SDK reintentara errores de conexión hasta 1 hora.
            timeout=int(timeout * 1000),
            max_retries=max_reintentos,
            # Sin límite explícito OpenRouter reserva el máximo del modelo (p. ej. 65 536 tokens) y rechaza la
            # solicitud si el saldo no lo cubre; las salidas estructuradas de los agentes caben en ~4k tokens.
            max_tokens=max_tokens or settings.LLM_MAX_TOKENS,
            app_title="compras-ti-gobierno",
        )

    def invocar(self, rol: str, esquema: type[M], sistema: str, contexto: dict[str, Any]) -> RespuestaLLM:
        from langchain_core.messages import HumanMessage, SystemMessage

        estructurado = self.chat.with_structured_output(esquema, include_raw=True).with_config(
            run_name=f"{rol}:{self.modelo}", tags=[rol]
        )
        try:
            resultado = estructurado.invoke([SystemMessage(content=sistema), HumanMessage(content=_mensaje_usuario(contexto))])
        except Exception as exc:  # red, cuota, proveedor caído…
            raise ErrorAgente(f"Fallo del modelo {self.modelo} en {rol}: {exc}") from exc
        if resultado.get("parsing_error") or resultado.get("parsed") is None:
            raise ErrorAgente(f"El modelo {self.modelo} devolvió una salida que no cumple el contrato "
                              f"{esquema.__name__}: {resultado.get('parsing_error')}")
        uso = getattr(resultado.get("raw"), "usage_metadata", None) or {}
        return RespuestaLLM(objeto=resultado["parsed"], modelo=self.modelo,
                            tokens_entrada=int(uso.get("input_tokens", 0)), tokens_salida=int(uso.get("output_tokens", 0)))


class LLMClaudeCLI:
    """Claude vía el puente local ``scripts/claude_cli_proxy.py`` (API compatible con OpenAI → ``claude -p``).

    Usa ``langchain_openai.ChatOpenAI`` con ``response_format=json_schema``: el puente pasa el esquema a
    ``claude -p --json-schema`` y Claude Code valida la salida estructurada. En la bitácora queda el id real del
    modelo devuelto por Claude Code (p. ej. ``claude-sonnet-5-5``).
    """

    def __init__(self, modelo: str, *, base_url: str | None = None, token: str | None = None,
                 timeout: float | None = None, max_reintentos: int = 1):
        from langchain_openai import ChatOpenAI

        self.modelo = modelo
        self.chat = ChatOpenAI(
            model=modelo,
            base_url=base_url or settings.OPENAI_API_BASE,
            api_key=token or settings.CLAUDE_PROXY_TOKEN,
            timeout=timeout or settings.LLM_TIMEOUT_SEGUNDOS,  # ChatOpenAI: segundos
            max_retries=max_reintentos,
            max_tokens=settings.LLM_MAX_TOKENS,
        )

    def invocar(self, rol: str, esquema: type[M], sistema: str, contexto: dict[str, Any]) -> RespuestaLLM:
        from langchain_core.messages import HumanMessage, SystemMessage

        estructurado = self.chat.with_structured_output(esquema, method="json_schema", include_raw=True).with_config(
            run_name=f"{rol}:claude-cli/{self.modelo}", tags=[rol, "claude-cli"]
        )
        try:
            resultado = estructurado.invoke([SystemMessage(content=sistema), HumanMessage(content=_mensaje_usuario(contexto))])
        except Exception as exc:
            raise ErrorAgente(f"Fallo del modelo claude-cli/{self.modelo} en {rol}: {exc}") from exc
        if resultado.get("parsing_error") or resultado.get("parsed") is None:
            raise ErrorAgente(f"El modelo claude-cli/{self.modelo} devolvió una salida que no cumple el contrato "
                              f"{esquema.__name__}: {resultado.get('parsing_error')}")
        crudo = resultado.get("raw")
        uso = getattr(crudo, "usage_metadata", None) or {}
        modelo_real = (getattr(crudo, "response_metadata", None) or {}).get("model_name") or self.modelo
        return RespuestaLLM(objeto=resultado["parsed"], modelo=modelo_real,
                            tokens_entrada=int(uso.get("input_tokens", 0)), tokens_salida=int(uso.get("output_tokens", 0)))


GuionLLM = Callable[[str, type[BaseModel], dict[str, Any]], dict[str, Any]]


class LLMSimulado:
    """Modo mock: un guion determinista ``(rol, esquema, contexto) -> dict`` reemplaza al modelo.

    La llamada se envuelve en un ``RunnableLambda`` para que aparezca en las trazas de LangChain/MLflow
    igual que un modelo real, y la salida se valida con el mismo contrato Pydantic.
    """

    def __init__(self, modelo: str, guion: GuionLLM):
        self.modelo = modelo
        self.guion = guion
        self.llamadas: list[tuple[str, str]] = []

    def invocar(self, rol: str, esquema: type[M], sistema: str, contexto: dict[str, Any]) -> RespuestaLLM:
        from langchain_core.runnables import RunnableLambda

        self.llamadas.append((rol, esquema.__name__))
        ejecutable = RunnableLambda(lambda ctx: self.guion(rol, esquema, ctx)).with_config(
            run_name=f"{rol}:{self.modelo}", tags=[rol, "simulado"]
        )
        try:
            objeto = esquema.model_validate(ejecutable.invoke(contexto))
        except ValidationError as exc:
            raise ErrorAgente(f"Salida simulada inválida para {esquema.__name__}: {exc}") from exc
        tokens_entrada = len(sistema.split()) + len(json.dumps(contexto, default=str).split())
        return RespuestaLLM(objeto=objeto, modelo=self.modelo, tokens_entrada=tokens_entrada,
                            tokens_salida=len(objeto.model_dump_json().split()))


def openrouter_configurado() -> bool:
    return (settings.OPENROUTER_API_KEY or "").strip() not in PLACEHOLDERS_API_KEY


def claude_cli_configurado() -> bool:
    return bool(settings.CLAUDE_PROXY_TOKEN and settings.OPENAI_API_BASE)


def llm_configurado() -> bool:
    """True si el proveedor elegido en ``LLM_PROVIDER`` tiene sus credenciales."""
    return claude_cli_configurado() if settings.LLM_PROVIDER == "claude-cli" else openrouter_configurado()


def crear_llms_openrouter() -> tuple[LLMOpenRouter, LLMOpenRouter]:
    """Devuelve (principal, auditor). El auditor debe ser de otro proveedor para la validación cruzada."""
    if not openrouter_configurado():
        raise ErrorAgente("OPENROUTER_API_KEY no está configurada en .env")
    return LLMOpenRouter(settings.MODELO_PRINCIPAL), LLMOpenRouter(settings.MODELO_AUDITOR)


def crear_llms_claude_cli() -> tuple[LLMClaudeCLI, LLMClaudeCLI]:
    if not claude_cli_configurado():
        raise ErrorAgente("LLM_PROVIDER=claude-cli requiere CLAUDE_PROXY_TOKEN y OPENAI_API_BASE en .env")
    return LLMClaudeCLI(settings.MODELO_PRINCIPAL), LLMClaudeCLI(settings.MODELO_AUDITOR)


def crear_llms_reales(proveedor: str | None = None):
    proveedor = proveedor or settings.LLM_PROVIDER
    if proveedor == "claude-cli":
        return crear_llms_claude_cli()
    if proveedor == "openrouter":
        return crear_llms_openrouter()
    raise ErrorAgente(f"LLM_PROVIDER desconocido: {proveedor}")


# ============================================================================ Herramientas MCP
NOMBRES_HERRAMIENTAS = (
    "buscar_codigo_insumo", "auditar_sesgo_y_marcas", "consultar_plantillas_rag", "verificar_regla_producto_superior",
)


class ClienteHerramientas(Protocol):
    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> dict[str, Any]: ...


class ClienteHerramientasEnProceso:
    """Ejecuta la misma lógica determinista del servidor MCP sin red (pruebas y modo local)."""

    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        from mcp_server import herramientas

        if nombre not in NOMBRES_HERRAMIENTAS:
            raise ErrorAgente(f"Herramienta MCP desconocida: {nombre}")
        try:
            return getattr(herramientas, nombre)(**argumentos)
        except Exception as exc:
            raise ErrorAgente(f"La herramienta {nombre} falló: {exc}") from exc


class ClienteMCP:
    """Cliente del servidor MCP por protocolo (``streamable-http`` o una sesión inyectada).

    ``fabrica_sesion`` es un *async context manager* que entrega una ``ClientSession`` ya inicializada;
    por defecto se conecta a ``url`` por HTTP.
    """

    def __init__(self, url: str | None = None, fabrica_sesion: Callable[[], Any] | None = None):
        self.url = url or settings.MCP_URL
        self.fabrica_sesion = fabrica_sesion or self._sesion_http

    def _sesion_http(self):
        from contextlib import asynccontextmanager

        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        @asynccontextmanager
        async def sesion():
            async with streamablehttp_client(self.url) as (lectura, escritura, _):
                async with ClientSession(lectura, escritura) as cliente:
                    await cliente.initialize()
                    yield cliente

        return sesion()

    async def _llamar(self, nombre: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        async with self.fabrica_sesion() as cliente:
            resultado = await cliente.call_tool(nombre, argumentos)
        if resultado.isError:
            texto = " ".join(getattr(c, "text", "") for c in resultado.content)
            raise ErrorAgente(f"La herramienta MCP {nombre} devolvió error: {texto}")
        if resultado.structuredContent is not None:
            return resultado.structuredContent
        return json.loads(resultado.content[0].text)

    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        import anyio

        try:
            return anyio.run(self._llamar, nombre, argumentos)
        except ErrorAgente:
            raise
        except Exception as exc:
            raise ErrorAgente(f"No fue posible invocar la herramienta MCP {nombre}: {exc}") from exc


def crear_cliente_herramientas() -> ClienteHerramientas:
    return ClienteMCP(settings.MCP_URL) if settings.MCP_URL else ClienteHerramientasEnProceso()


# ============================================================================ Eventos Kafka
class PublicadorEventos(Protocol):
    def publicar(self, evento: dict[str, Any]) -> None: ...


class PublicadorMemoria:
    def __init__(self) -> None:
        self.eventos: list[dict[str, Any]] = []

    def publicar(self, evento: dict[str, Any]) -> None:
        self.eventos.append(evento)


class PublicadorKafka:
    """Publica los eventos de avance en ``KAFKA_TOPIC_AVANCE_AGENTES`` (clave = expediente)."""

    def __init__(self, topico: str | None = None, bootstrap: str | None = None, productor: Any = None):
        self.topico = topico or settings.KAFKA_TOPIC_AVANCE_AGENTES
        self.bootstrap = bootstrap or settings.KAFKA_BOOTSTRAP_SERVERS
        self._productor = productor

    @property
    def productor(self):
        if self._productor is None:
            from kafka import KafkaProducer

            from core.eventos import serializar

            self._productor = KafkaProducer(
                bootstrap_servers=self.bootstrap, value_serializer=serializar,
                key_serializer=lambda k: str(k).encode("utf-8"), acks="all", retries=3,
            )
        return self._productor

    def publicar(self, evento: dict[str, Any]) -> None:
        # La bitácora es la fuente de verdad: un fallo del bus se registra pero no detiene al agente.
        try:
            self.productor.send(self.topico, key=evento.get("expediente_id"), value=evento)
            self.productor.flush(timeout=10)
        except Exception:
            logger.exception("No se pudo publicar el evento de avance en Kafka: %s", evento.get("agente_rol"))


# ============================================================================ MLflow
_MLFLOW_CONFIGURADO = False
_MLFLOW_REINTENTAR_DESDE = 0.0

# USD por millón de tokens (entrada, salida) para el COSTO ESTIMADO de la traza; la clave se busca como subcadena
# del id del modelo. Son valores de referencia: ajústelos con LLM_PRECIOS_USD_POR_MILLON='{"modelo": [ent, sal]}'.
PRECIOS_REFERENCIA_USD_POR_MILLON: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60), "deepseek-chat": (0.28, 0.42),
    "haiku": (1.0, 5.0), "sonnet": (3.0, 15.0), "opus": (5.0, 25.0),
}


def _mlflow_alcanzable(uri: str, timeout: float = 1.5) -> bool:
    """Sondeo TCP del servidor de seguimiento (los URI locales, p. ej. ``file:``, siempre se consideran válidos)."""
    import socket
    from urllib.parse import urlparse

    u = urlparse(uri or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        return True
    try:
        with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout):
            return True
    except OSError:
        return False


def precio_modelo(modelo: str) -> tuple[float, float] | None:
    """Precio de referencia (USD por millón de tokens de entrada, salida) o None si el modelo no está en la tabla."""
    tabla = dict(PRECIOS_REFERENCIA_USD_POR_MILLON)
    try:
        tabla.update({k: tuple(v) for k, v in json.loads(os.environ.get("LLM_PRECIOS_USD_POR_MILLON") or "{}").items()})
    except Exception:
        logger.warning("LLM_PRECIOS_USD_POR_MILLON no es un JSON válido; se usa la tabla de referencia")
    modelo = (modelo or "").lower()
    for clave in sorted(tabla, key=len, reverse=True):
        if clave.lower() in modelo:
            return float(tabla[clave][0]), float(tabla[clave][1])
    return None


def metricas_traza_expediente(estado_inicial: dict, estado: dict, latencia_ms: int) -> tuple[dict[str, Any], dict[str, float]]:
    """Parámetros y métricas de la ejecución principal de un expediente, leídos de su bitácora: modelos,
    latencia, tokens, costo estimado y resultado de la auditoría anti-sesgo."""
    from core.models import BitacoraGobernanza

    registros = list(BitacoraGobernanza.objects.filter(hash_actual__in=estado.get("hashes_bitacora") or []))
    modelos: list[str] = []
    tokens_entrada = tokens_salida = 0
    costo, costo_completo = 0.0, True
    for r in registros:
        tokens_entrada += r.tokens_entrada
        tokens_salida += r.tokens_salida
        del_paso = [m.strip() for m in (r.modelo_llm or "").split(",") if m.strip() and m.strip() != "determinista"]
        modelos.extend(del_paso)
        if not del_paso or not (r.tokens_entrada or r.tokens_salida):
            continue
        precios = [precio_modelo(m) for m in del_paso]
        if any(p is None for p in precios):
            costo_completo = False
        conocidos = [p for p in precios if p is not None]
        if conocidos:  # un paso con varios modelos reparte sus tokens a partes iguales
            costo += sum(r.tokens_entrada * p[0] + r.tokens_salida * p[1] for p in conocidos) / len(conocidos) / 1e6

    antisesgo = "no_aplica"
    expediente_id = estado_inicial.get("expediente_id")
    if expediente_id and estado_inicial.get("oferta_id") is None:
        aprobada = ExpedienteCompra.objects.filter(pk=expediente_id).values_list(
            "auditoria_antisesgo_aprobada", flat=True).first()
        antisesgo = "aprobado" if aprobada else "no_aprobado"
    parametros = {
        "modelos": ", ".join(dict.fromkeys(modelos)) or "determinista",
        "antisesgo_resultado": antisesgo,
        "costo_estimado_completo": costo_completo,
    }
    metricas = {
        "latencia_ms": float(latencia_ms),
        "latencia_llm_ms": float(sum(r.latencia_ms for r in registros)),
        "tokens_entrada": float(tokens_entrada),
        "tokens_salida": float(tokens_salida),
        "costo_estimado_usd": round(costo, 6),
        "ciclos_reredaccion": float(estado.get("ciclo_reredaccion", 0) or 0),
        "salida_de_escape": float(bool(estado.get("salida_de_escape"))),
    }
    if antisesgo != "no_aplica":
        metricas["antisesgo_aprobado"] = float(antisesgo == "aprobado")
    return parametros, metricas


def registrar_traza_expediente(corrida: "CorridaMLflow", estado_inicial: dict, estado: dict, latencia_ms: int) -> None:
    """Registra en MLflow la traza de la ejecución principal. Nunca propaga errores: la observabilidad no puede
    romper una solicitud (MLflow apagado, red caída o cualquier fallo al calcular las métricas)."""
    try:
        if not getattr(corrida, "activa", False):
            return
        parametros, metricas = metricas_traza_expediente(estado_inicial, estado, latencia_ms)
        corrida.registrar(parametros, metricas)
    except Exception:
        logger.exception("No se pudo registrar la traza del expediente en MLflow")


def configurar_mlflow() -> bool:
    """Activa ``mlflow.langchain.autolog()`` una sola vez. Devuelve False si está deshabilitado o no disponible."""
    global _MLFLOW_CONFIGURADO
    if not settings.AGENTES_MLFLOW_HABILITADO:
        return False
    if _MLFLOW_CONFIGURADO:
        return True
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "2")
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "15")
    global _MLFLOW_REINTENTAR_DESDE
    if time.monotonic() < _MLFLOW_REINTENTAR_DESDE:
        return False
    if not _mlflow_alcanzable(settings.MLFLOW_TRACKING_URI):
        # Servidor apagado: no se reintenta durante un minuto para no demorar cada solicitud.
        _MLFLOW_REINTENTAR_DESDE = time.monotonic() + 60
        logger.warning("MLflow no responde en %s; se continúa sin trazas (la bitácora sigue activa)",
                       settings.MLFLOW_TRACKING_URI)
        return False
    try:
        import mlflow
        import mlflow.langchain  # noqa: F401  (registra el flavor de autolog)

        mlflow.set_tracking_uri(settings.MLFLOW_TRACKING_URI)
        mlflow.set_experiment(settings.MLFLOW_EXPERIMENTO_AGENTES)
        mlflow.langchain.autolog(log_traces=True, silent=True)
    except Exception:
        logger.exception("MLflow no disponible; se continúa sin trazas (la bitácora sigue activa)")
        return False
    _MLFLOW_CONFIGURADO = True
    return True


class CorridaMLflow:
    """Context manager de una corrida MLflow por ejecución de grafo (no-op si MLflow está deshabilitado)."""

    def __init__(self, nombre: str, etiquetas: dict[str, str]):
        self.nombre, self.etiquetas = nombre, etiquetas
        self.activa = False

    def __enter__(self):
        if configurar_mlflow():
            try:
                import mlflow

                # Anidada si ya hay una corrida activa (p. ej. la suite de evaluación por caso).
                mlflow.start_run(run_name=self.nombre, tags=self.etiquetas, nested=mlflow.active_run() is not None)
                self.activa = True
            except Exception:
                logger.exception("No se pudo abrir la corrida MLflow")
        return self

    def registrar(self, parametros: dict[str, Any], metricas: dict[str, float]) -> None:
        if not self.activa:
            return
        try:
            import mlflow

            mlflow.log_params({k: str(v)[:500] for k, v in parametros.items()})
            mlflow.log_metrics(metricas)
        except Exception:
            logger.exception("No se pudieron registrar métricas en MLflow")

    def __exit__(self, tipo, valor, traza):
        if self.activa:
            try:
                import mlflow

                mlflow.end_run(status="FAILED" if tipo else "FINISHED")
            except Exception:
                logger.exception("No se pudo cerrar la corrida MLflow")
        return False


# ============================================================================ Dependencias e instrumentación
@dataclass
class Dependencias:
    llm_principal: ProveedorLLM
    llm_auditor: ProveedorLLM
    herramientas: ClienteHerramientas = field(default_factory=ClienteHerramientasEnProceso)
    publicador: PublicadorEventos = field(default_factory=PublicadorMemoria)

    @classmethod
    def produccion(cls, llm: str = "auto") -> "Dependencias":
        """Servicios reales (MCP, Kafka). ``llm``: ``auto`` (= ``LLM_PROVIDER``), ``openrouter``, ``claude-cli``
        o ``simulado`` (agentes deterministas, registrados como ``simulado/...`` en la bitácora)."""
        if llm == "simulado":
            from .simulado import crear_llms_simulados

            principal, auditor = crear_llms_simulados()
        else:
            principal, auditor = crear_llms_reales(None if llm == "auto" else llm)
        publicador: PublicadorEventos = PublicadorKafka() if settings.AGENTES_KAFKA_HABILITADO else PublicadorMemoria()
        return cls(principal, auditor, crear_cliente_herramientas(), publicador)


class ContextoNodo:
    """Acumula modelos, tokens y llamadas a herramientas de un nodo para su registro en bitácora."""

    def __init__(self, deps: Dependencias):
        self.deps = deps
        self.modelos: list[str] = []
        self.tokens_entrada = 0
        self.tokens_salida = 0
        self.herramientas_usadas: list[str] = []

    def llm(self, cual: str, rol: str, esquema: type[M], sistema: str, contexto: dict[str, Any]) -> M:
        proveedor = self.deps.llm_principal if cual == "principal" else self.deps.llm_auditor
        respuesta = proveedor.invocar(rol, esquema, sistema, contexto)
        self.modelos.append(respuesta.modelo)
        self.tokens_entrada += respuesta.tokens_entrada
        self.tokens_salida += respuesta.tokens_salida
        return respuesta.objeto  # type: ignore[return-value]

    def herramienta(self, nombre: str, **argumentos: Any) -> dict[str, Any]:
        self.herramientas_usadas.append(nombre)
        return self.deps.herramientas.llamar(nombre, argumentos)


CuerpoNodo = Callable[[dict, ContextoNodo], tuple[dict, dict]]


def instrumentar(deps: Dependencias, *, agente_rol: str, fase: str, grafo: str,
                 entrada: Callable[[dict], dict]) -> Callable[[CuerpoNodo], Callable[[dict], dict]]:
    """Envuelve un nodo LangGraph para que:

    a) publique su evento de avance en Kafka (``eventos-compras-ti``),
    b) guarde entrada, salida, modelo, tokens, latencia y hash SHA-256 en ``BitacoraGobernanza``,
    c) quede trazado en MLflow (el nodo corre dentro del grafo con ``mlflow.langchain.autolog``).

    El cuerpo devuelve ``(salida_estructurada, actualizacion_de_estado)``. Si un LLM o una herramienta
    falla (``ErrorAgente``), el nodo activa la Salida de Escape en lugar de propagar datos inventados.
    """

    def decorador(cuerpo: CuerpoNodo) -> Callable[[dict], dict]:
        @wraps(cuerpo)
        def nodo(estado: dict) -> dict:
            ctx = ContextoNodo(deps)
            inicio = time.perf_counter()
            try:
                salida, actualizacion = cuerpo(estado, ctx)
            except ErrorAgente as exc:
                motivo = f"[{agente_rol}] {exc}"
                salida = {"salida_de_escape": True, "motivo_escape": motivo, "error": str(exc)}
                actualizacion = {"salida_de_escape": True, "motivo_escape": motivo}
            latencia_ms = int((time.perf_counter() - inicio) * 1000)

            expediente = ExpedienteCompra.objects.get(pk=estado["expediente_id"])
            salida_registro = {**salida, "herramientas_mcp": ctx.herramientas_usadas}
            registro = registrar_paso_bitacora(
                expediente,
                agente_rol=agente_rol,
                fase=fase,
                entrada_resumen=entrada(estado),
                salida_estructurada=salida_registro,
                modelo_llm=", ".join(dict.fromkeys(ctx.modelos)) or "determinista",
                tokens_entrada=ctx.tokens_entrada,
                tokens_salida=ctx.tokens_salida,
                latencia_ms=latencia_ms,
                evaluacion_oferta=(
                    EvaluacionOferta.objects.get(pk=estado["oferta_id"]) if estado.get("oferta_id") else None
                ),
            )
            deps.publicador.publicar({
                "tipo": "AVANCE_AGENTE",
                "grafo": grafo,
                "expediente_id": expediente.pk,
                "codigo_expediente": expediente.codigo_expediente,
                "agente_rol": agente_rol,
                "fase": fase,
                "paso_numero": registro.paso_numero,
                "hash_actual": registro.hash_actual,
                "salida_de_escape": bool(actualizacion.get("salida_de_escape", estado.get("salida_de_escape"))),
                "modelo_llm": registro.modelo_llm,
                "tokens_entrada": ctx.tokens_entrada,
                "tokens_salida": ctx.tokens_salida,
                "latencia_ms": latencia_ms,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            return {**actualizacion, "hashes_bitacora": [registro.hash_actual],
                    "tokens_totales": ctx.tokens_entrada + ctx.tokens_salida}

        return nodo

    return decorador
