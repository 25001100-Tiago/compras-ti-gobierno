"""Control de acceso basado en roles (RBAC) y autenticación JWT de la API (v2).

- 5 roles base (``ROLES_BASE``), sembrados automáticamente por la migración ``0005`` y por
  ``seed_datos_ti`` junto con un usuario de prueba por rol.
- Permisos con forma ``recurso.accion``; los endpoints los exigen con :func:`exigir_permiso`.
- La **firma técnica** y el **Visto Bueno** no son delegables: se exigen por código de rol
  (``analista_ti`` / ``directordti``) con :func:`exigir_rol`, además del permiso.
- Tokens JWT HS256 firmados con ``settings.JWT_SECRET``; incluyen una huella del hash de contraseña,
  de modo que cambiar la contraseña invalida los tokens emitidos.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any, Optional

import jwt
from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone
from ninja.errors import HttpError
from ninja.security import HttpBearer

# =========================================================================== catálogo de permisos
PERMISOS: dict[str, str] = {
    "usuarios.gestionar": "Alta, baja y cambios de usuarios",
    "roles.gestionar": "Alta, baja y cambios de roles",
    "rag.gestionar": "ABC de documentos precedentes (RAG)",
    "insumos.gestionar": "ABC de códigos de insumo y sugerencias",
    "expedientes.crear": "Cargar oficios de solicitud",
    "expedientes.procesar": "Procesar expedientes: ofertas y selección de código de insumo",
    "expedientes.firmar": "Firma técnica del expediente",
    "expedientes.visto_bueno": "Visto Bueno final del expediente",
    "expedientes.ver_todos": "Consultar todos los expedientes",
    "expedientes.ver_propios": "Consultar solo los expedientes propios",
    "justificaciones.gestionar": "Gestionar justificaciones técnicas",
    "plantillas.generar": "Generar plantillas y documentos",
    "dictamenes.revisar": "Revisar dictámenes y solicitar correcciones a los agentes",
    "bitacora.ver": "Consultar la bitácora de gobernanza",
    "bitacora.verificar": "Verificar la integridad SHA-256 de la bitácora",
    "documentos.descargar": "Descargar documentos oficiales (.docx)",
}
# Acciones ligadas a un rol base concreto: un rol personalizado no puede recibirlas.
PERMISOS_RESERVADOS = frozenset({"expedientes.firmar", "expedientes.visto_bueno"})

ROL_ADMIN = "admin"
ROL_ANALISTA = "analista_ti"
ROL_DIRECTOR = "directordti"
ROL_AUDITOR = "auditor"
ROL_SOLICITANTE = "solicitante"

ROLES_BASE: dict[str, dict[str, Any]] = {
    ROL_ADMIN: {
        "nombre": "Administrador del sistema",
        "descripcion": "Gestión total de usuarios, roles, ABC de documentos RAG y ABC de códigos de insumo.",
        "permisos": ["usuarios.gestionar", "roles.gestionar", "rag.gestionar", "insumos.gestionar",
                     "expedientes.ver_todos", "bitacora.ver", "documentos.descargar"],
    },
    ROL_ANALISTA: {
        "nombre": "Analista de TI",
        "descripcion": "Crea y procesa expedientes, gestiona justificaciones técnicas, selecciona códigos de "
                       "insumo, genera plantillas y firma técnicamente el expediente.",
        "permisos": ["expedientes.crear", "expedientes.procesar", "expedientes.firmar", "expedientes.ver_todos",
                     "insumos.gestionar", "justificaciones.gestionar", "plantillas.generar", "bitacora.ver",
                     "documentos.descargar"],
    },
    ROL_DIRECTOR: {
        "nombre": "Director(a) de TI",
        "descripcion": "Revisa expedientes firmados por el analista de TI y da el Visto Bueno final o los "
                       "devuelve con observaciones; revisa y aprueba justificaciones técnicas de marcas.",
        "permisos": ["expedientes.visto_bueno", "dictamenes.revisar", "justificaciones.gestionar",
                     "expedientes.ver_todos", "bitacora.ver", "documentos.descargar"],
    },
    ROL_AUDITOR: {
        "nombre": "Auditor",
        "descripcion": "Consulta expedientes y dictámenes y verifica la integridad de la bitácora SHA-256.",
        "permisos": ["expedientes.ver_todos", "bitacora.ver", "bitacora.verificar", "documentos.descargar"],
    },
    ROL_SOLICITANTE: {
        "nombre": "Solicitante",
        "descripcion": "Carga el oficio inicial y consulta el estado de sus propios expedientes.",
        "permisos": ["expedientes.crear", "expedientes.ver_propios"],
    },
}

# Un usuario de prueba por rol (username = código del rol).
USUARIOS_PRUEBA: dict[str, str] = {
    ROL_ADMIN: "Administración de Pruebas",
    ROL_ANALISTA: "Analista de TI de Pruebas",
    ROL_DIRECTOR: "Director(a) de TI de Pruebas",
    ROL_AUDITOR: "Auditoría de Pruebas",
    ROL_SOLICITANTE: "Unidad Solicitante de Pruebas",
}


def password_usuarios_prueba() -> Optional[str]:
    """Contraseña de los usuarios de prueba: ``USUARIOS_PRUEBA_PASSWORD``; con DEBUG y sin variable, la de
    desarrollo. En producción sin variable devuelve None ⇒ usuarios con contraseña inutilizable."""
    if settings.USUARIOS_PRUEBA_PASSWORD:
        return settings.USUARIOS_PRUEBA_PASSWORD
    return settings.USUARIOS_PRUEBA_PASSWORD_DEV if settings.DEBUG else None


def sembrar_roles_y_usuarios(Rol, Usuario) -> dict[str, int]:
    """Crea/actualiza (idempotente) los 5 roles base y un usuario de prueba por rol.

    Recibe las clases de modelo para poder usarse desde una migración (modelos históricos).
    Nunca sobrescribe la contraseña de un usuario existente.
    """
    from django.contrib.auth.hashers import make_password

    roles_creados = usuarios_creados = 0
    password = password_usuarios_prueba()
    for codigo, datos in ROLES_BASE.items():
        rol, creado = Rol.objects.update_or_create(
            codigo=codigo, defaults={**datos, "es_sistema": True},
        )
        roles_creados += int(creado)
        _, creado = Usuario.objects.get_or_create(
            username=codigo,
            defaults={"nombre_completo": USUARIOS_PRUEBA[codigo], "rol": rol,
                      "password": make_password(password)},  # None ⇒ contraseña inutilizable
        )
        usuarios_creados += int(creado)
    return {"roles_creados": roles_creados, "usuarios_creados": usuarios_creados}


# =========================================================================== JWT
_ALGORITMO = "HS256"
_EMISOR = "compras-ti-gobierno"


def _huella_password(usuario) -> str:
    return hashlib.sha256((usuario.password or "").encode()).hexdigest()[:16]


def emitir_token(usuario) -> dict[str, Any]:
    ahora = timezone.now()
    expira = ahora + timedelta(minutes=settings.JWT_EXPIRACION_MINUTOS)
    carga = {"sub": str(usuario.pk), "usr": usuario.username, "rol": usuario.rol.codigo,
             "pwd": _huella_password(usuario), "iss": _EMISOR, "iat": int(ahora.timestamp()),
             "exp": int(expira.timestamp())}
    return {"access_token": jwt.encode(carga, settings.JWT_SECRET, algorithm=_ALGORITMO),
            "token_type": "bearer", "expira_en": expira}


def usuario_desde_token(token: str):
    """Usuario activo del token, o None si el token es inválido, expiró o ya no corresponde."""
    from core.models import Usuario

    try:
        carga = jwt.decode(token, settings.JWT_SECRET, algorithms=[_ALGORITMO], issuer=_EMISOR,
                           options={"require": ["sub", "exp", "iat", "iss"]})
        usuario = Usuario.objects.select_related("rol").get(pk=int(carga["sub"]), activo=True)
    except (jwt.PyJWTError, Usuario.DoesNotExist, ValueError, TypeError):
        return None
    if carga.get("pwd") != _huella_password(usuario):  # contraseña cambiada después de emitir el token
        return None
    return usuario


class AutenticacionJWT(HttpBearer):
    """``Authorization: Bearer <jwt>``. Con ``permitir_query`` acepta también ``?token=`` (EventSource y
    enlaces de descarga, que no pueden enviar cabeceras)."""

    def __init__(self, permitir_query: bool = False) -> None:
        super().__init__()
        self.permitir_query = permitir_query

    def __call__(self, request: HttpRequest):
        cabecera = request.headers.get(self.header, "")
        partes = cabecera.split(" ", 1)
        token = partes[1].strip() if len(partes) == 2 and partes[0].lower() == "bearer" else ""
        if not token and self.permitir_query:
            token = request.GET.get("token", "")
        return self.authenticate(request, token) if token else None

    def authenticate(self, request: HttpRequest, token: str):
        return usuario_desde_token(token)


auth_jwt = AutenticacionJWT()
auth_jwt_query = AutenticacionJWT(permitir_query=True)


def exigir_permiso(request, *permisos: str):
    """Devuelve el usuario autenticado o 403 si su rol no concede ninguno de los permisos."""
    usuario = request.auth
    if not usuario.tiene_permiso(*permisos):
        raise HttpError(403, f"El rol '{usuario.rol.codigo}' no tiene permiso para esta acción "
                             f"(requiere: {' o '.join(permisos)}).")
    return usuario


def exigir_rol(request, codigo_rol: str, permiso: str):
    """Para acciones no delegables (firma técnica, Visto Bueno): rol exacto + permiso."""
    usuario = request.auth
    if usuario.rol.codigo != codigo_rol or not usuario.tiene_permiso(permiso):
        raise HttpError(403, f"Solo el rol '{codigo_rol}' puede realizar esta acción.")
    return usuario
