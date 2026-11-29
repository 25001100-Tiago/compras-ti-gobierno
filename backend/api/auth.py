"""Autenticación JWT (v2): ``POST /api/auth/login`` y ``GET /api/auth/me``."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from django.contrib.auth.hashers import make_password
from django.utils import timezone
from ninja import Router, Schema
from ninja.errors import HttpError

from core.models import Usuario
from core.rbac import PERMISOS, auth_jwt, emitir_token

router = Router(tags=["autenticación"])

# Hash ficticio para igualar el tiempo de respuesta cuando el usuario no existe (evita enumerar usuarios).
_HASH_FICTICIO = make_password("contrasena-ficticia-para-tiempo-constante")


class LoginIn(Schema):
    username: str
    password: str


class UsuarioOut(Schema):
    id: int
    username: str
    nombre_completo: str
    email: str
    rol: str
    rol_nombre: str
    permisos: list[str]
    activo: bool
    ultimo_acceso: Optional[datetime]
    creado_en: datetime


class LoginOut(Schema):
    access_token: str
    token_type: str
    expira_en: datetime
    usuario: UsuarioOut


def usuario_out(u: Usuario) -> dict:
    return {"id": u.pk, "username": u.username, "nombre_completo": u.nombre_completo, "email": u.email,
            "rol": u.rol.codigo, "rol_nombre": u.rol.nombre,
            "permisos": sorted(p for p in (u.rol.permisos or []) if p in PERMISOS),
            "activo": u.activo, "ultimo_acceso": u.ultimo_acceso, "creado_en": u.creado_en}


@router.post("/login", response=LoginOut, auth=None)
def login(request, datos: LoginIn):
    """Intercambia usuario y contraseña por un token JWT (``Authorization: Bearer <token>``)."""
    usuario = Usuario.objects.select_related("rol").filter(username=datos.username.strip()).first()
    if usuario is None:
        from django.contrib.auth.hashers import check_password

        check_password(datos.password, _HASH_FICTICIO)
        raise HttpError(401, "Usuario o contraseña inválidos.")
    if not usuario.check_password(datos.password) or not usuario.activo:
        raise HttpError(401, "Usuario o contraseña inválidos.")
    usuario.ultimo_acceso = timezone.now()
    Usuario.objects.filter(pk=usuario.pk).update(ultimo_acceso=usuario.ultimo_acceso)
    return {**emitir_token(usuario), "usuario": usuario_out(usuario)}


@router.get("/me", response=UsuarioOut, auth=auth_jwt)
def me(request):
    """Usuario autenticado, su rol y permisos efectivos."""
    return usuario_out(request.auth)
