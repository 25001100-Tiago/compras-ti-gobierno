"""Administración RBAC (v2), solo rol con ``usuarios.gestionar`` / ``roles.gestionar`` (``admin``).

- ``/api/usuarios``: ABC de usuarios. La baja es lógica (``activo=False``) para conservar la trazabilidad de
  firmas y bitácora.
- ``/api/roles``: ABC de roles. Los 5 roles base (``es_sistema``) no se eliminan ni cambian sus permisos.
"""
from __future__ import annotations

import re
from typing import Optional

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from ninja import Router, Schema
from ninja.errors import HttpError

from core.models import Rol, Usuario
from core.rbac import PERMISOS, PERMISOS_RESERVADOS, auth_jwt, exigir_permiso

from .auth import UsuarioOut, usuario_out

router = Router(tags=["administración"], auth=auth_jwt)

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,64}$")
_CODIGO_ROL_RE = re.compile(r"^[a-z][a-z0-9_]{2,31}$")


# =========================================================================== validaciones
def _validar_password(password: str) -> None:
    try:
        validate_password(password)
    except ValidationError as exc:
        raise HttpError(400, "Contraseña no válida: " + " ".join(exc.messages)) from exc


def _validar_email(email: str) -> None:
    if email:
        try:
            validate_email(email)
        except ValidationError as exc:
            raise HttpError(400, f"Correo electrónico inválido: {email}") from exc


def _rol_por_codigo(codigo: str) -> Rol:
    rol = Rol.objects.filter(codigo=codigo).first()
    if rol is None:
        raise HttpError(400, f"El rol '{codigo}' no existe.")
    return rol


def _validar_permisos(permisos: list[str]) -> list[str]:
    desconocidos = sorted(set(permisos) - set(PERMISOS))
    if desconocidos:
        raise HttpError(400, f"Permisos desconocidos: {', '.join(desconocidos)}. Válidos: {', '.join(PERMISOS)}.")
    reservados = sorted(set(permisos) & PERMISOS_RESERVADOS)
    if reservados:
        raise HttpError(400, f"Permisos reservados a roles base (firma técnica / Vo.Bo.): {', '.join(reservados)}.")
    return sorted(set(permisos))


# =========================================================================== usuarios
class UsuarioIn(Schema):
    username: str
    nombre_completo: str
    email: str = ""
    password: str
    rol: str
    activo: bool = True


class UsuarioUpdateIn(Schema):
    nombre_completo: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    rol: Optional[str] = None
    activo: Optional[bool] = None


@router.get("/usuarios", response=list[UsuarioOut])
def listar_usuarios(request, rol: str = "", activo: Optional[bool] = None):
    exigir_permiso(request, "usuarios.gestionar")
    qs = Usuario.objects.select_related("rol")
    if rol:
        qs = qs.filter(rol__codigo=rol)
    if activo is not None:
        qs = qs.filter(activo=activo)
    return [usuario_out(u) for u in qs]


@router.post("/usuarios", response={201: UsuarioOut})
def crear_usuario(request, datos: UsuarioIn):
    exigir_permiso(request, "usuarios.gestionar")
    if not _USERNAME_RE.match(datos.username):
        raise HttpError(400, "username: 3 a 64 caracteres (letras, números, punto, guion o guion bajo).")
    if len(datos.nombre_completo.strip()) < 3:
        raise HttpError(400, "Indique el nombre completo.")
    _validar_email(datos.email.strip())
    _validar_password(datos.password)
    usuario = Usuario(username=datos.username, nombre_completo=datos.nombre_completo.strip(),
                      email=datos.email.strip(), rol=_rol_por_codigo(datos.rol), activo=datos.activo)
    usuario.set_password(datos.password)
    try:
        with transaction.atomic():
            usuario.save()
    except IntegrityError as exc:
        raise HttpError(409, f"Ya existe el usuario '{datos.username}'.") from exc
    return 201, usuario_out(usuario)


@router.get("/usuarios/{usuario_id}", response=UsuarioOut)
def detalle_usuario(request, usuario_id: int):
    exigir_permiso(request, "usuarios.gestionar")
    return usuario_out(get_object_or_404(Usuario.objects.select_related("rol"), pk=usuario_id))


@router.put("/usuarios/{usuario_id}", response=UsuarioOut)
def actualizar_usuario(request, usuario_id: int, datos: UsuarioUpdateIn):
    actor = exigir_permiso(request, "usuarios.gestionar")
    usuario = get_object_or_404(Usuario.objects.select_related("rol"), pk=usuario_id)
    cambios = datos.model_dump(exclude_unset=True)
    if usuario.pk == actor.pk and (cambios.get("activo") is False or
                                   ("rol" in cambios and cambios["rol"] != actor.rol.codigo)):
        raise HttpError(409, "No puede desactivarse ni cambiarse el rol a sí mismo.")
    if cambios.get("nombre_completo") is not None:
        if len(cambios["nombre_completo"].strip()) < 3:
            raise HttpError(400, "Indique el nombre completo.")
        usuario.nombre_completo = cambios["nombre_completo"].strip()
    if cambios.get("email") is not None:
        _validar_email(cambios["email"].strip())
        usuario.email = cambios["email"].strip()
    if cambios.get("rol"):
        usuario.rol = _rol_por_codigo(cambios["rol"])
    if cambios.get("activo") is not None:
        usuario.activo = cambios["activo"]
    if cambios.get("password"):
        _validar_password(cambios["password"])
        usuario.set_password(cambios["password"])  # invalida los tokens emitidos (huella de contraseña)
    usuario.save()
    return usuario_out(usuario)


@router.delete("/usuarios/{usuario_id}", response=UsuarioOut)
def baja_usuario(request, usuario_id: int):
    """Baja lógica: el usuario queda inactivo (sus firmas y registros de bitácora se conservan)."""
    actor = exigir_permiso(request, "usuarios.gestionar")
    usuario = get_object_or_404(Usuario.objects.select_related("rol"), pk=usuario_id)
    if usuario.pk == actor.pk:
        raise HttpError(409, "No puede darse de baja a sí mismo.")
    usuario.activo = False
    usuario.save(update_fields=["activo", "actualizado_en"])
    return usuario_out(usuario)


# =========================================================================== roles
class RolOut(Schema):
    id: int
    codigo: str
    nombre: str
    descripcion: str
    permisos: list[str]
    es_sistema: bool
    usuarios: int


class RolIn(Schema):
    codigo: str
    nombre: str
    descripcion: str = ""
    permisos: list[str] = []


class RolUpdateIn(Schema):
    nombre: Optional[str] = None
    descripcion: Optional[str] = None
    permisos: Optional[list[str]] = None


def _rol_out(rol: Rol) -> dict:
    return {"id": rol.pk, "codigo": rol.codigo, "nombre": rol.nombre, "descripcion": rol.descripcion,
            "permisos": list(rol.permisos or []), "es_sistema": rol.es_sistema, "usuarios": rol.usuarios.count()}


@router.get("/roles", response=list[RolOut])
def listar_roles(request):
    exigir_permiso(request, "roles.gestionar")
    return [_rol_out(r) for r in Rol.objects.all()]


@router.get("/roles/permisos")
def catalogo_permisos(request):
    """Catálogo de permisos asignables (los reservados solo existen en los roles base)."""
    exigir_permiso(request, "roles.gestionar")
    return [{"codigo": c, "descripcion": d, "reservado": c in PERMISOS_RESERVADOS} for c, d in PERMISOS.items()]


@router.post("/roles", response={201: RolOut})
def crear_rol(request, datos: RolIn):
    exigir_permiso(request, "roles.gestionar")
    if not _CODIGO_ROL_RE.match(datos.codigo):
        raise HttpError(400, "codigo: 3 a 32 caracteres en minúsculas, números o guion bajo, iniciando con letra.")
    if len(datos.nombre.strip()) < 3:
        raise HttpError(400, "Indique el nombre del rol.")
    rol = Rol(codigo=datos.codigo, nombre=datos.nombre.strip(), descripcion=datos.descripcion.strip(),
              permisos=_validar_permisos(datos.permisos), es_sistema=False)
    try:
        with transaction.atomic():
            rol.save()
    except IntegrityError as exc:
        raise HttpError(409, f"Ya existe el rol '{datos.codigo}'.") from exc
    return 201, _rol_out(rol)


@router.get("/roles/{rol_id}", response=RolOut)
def detalle_rol(request, rol_id: int):
    exigir_permiso(request, "roles.gestionar")
    return _rol_out(get_object_or_404(Rol, pk=rol_id))


@router.put("/roles/{rol_id}", response=RolOut)
def actualizar_rol(request, rol_id: int, datos: RolUpdateIn):
    exigir_permiso(request, "roles.gestionar")
    rol = get_object_or_404(Rol, pk=rol_id)
    cambios = datos.model_dump(exclude_unset=True)
    if cambios.get("permisos") is not None:
        if rol.es_sistema:
            raise HttpError(409, f"Los permisos del rol base '{rol.codigo}' no se modifican.")
        rol.permisos = _validar_permisos(cambios["permisos"])
    if cambios.get("nombre") is not None:
        if len(cambios["nombre"].strip()) < 3:
            raise HttpError(400, "Indique el nombre del rol.")
        rol.nombre = cambios["nombre"].strip()
    if cambios.get("descripcion") is not None:
        rol.descripcion = cambios["descripcion"].strip()
    rol.save()
    return _rol_out(rol)


@router.delete("/roles/{rol_id}", response={204: None})
def eliminar_rol(request, rol_id: int):
    exigir_permiso(request, "roles.gestionar")
    rol = get_object_or_404(Rol, pk=rol_id)
    if rol.es_sistema:
        raise HttpError(409, f"El rol base '{rol.codigo}' no se elimina.")
    if rol.usuarios.exists():
        raise HttpError(409, f"El rol '{rol.codigo}' tiene usuarios asignados: reasígnelos antes de eliminarlo.")
    rol.delete()
    return 204, None
