"""v2 · Bloque A — RBAC de 5 roles con JWT, flujo Firma técnica (analista_ti) → Visto Bueno (directordti),
ABC de códigos de insumo y regla condicional del código (Hardware obligatorio vs. Software opcional)."""
from __future__ import annotations

import io
import json
from datetime import timedelta

import jwt
import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.utils import timezone
from docx import Document

from agentes.grafo_especificacion import ejecutar_grafo_especificacion
from conftest import PASSWORD_PRUEBAS, auth_de, token_de
from core.models import (
    BitacoraGobernanza, CatalogoInsumo, CategoriaCompra, ExpedienteCompra, Rol, Usuario, codigo_insumo_obligatorio,
)
from core.rbac import PERMISOS, ROLES_BASE, password_usuarios_prueba, sembrar_roles_y_usuarios
from mcp_server import herramientas
from test_flujo_multiagente import (
    OFICIO_CON_MARCA, _respuesta_por_defecto, aprobar_justificacion_api, deps_mock, guion_principal_especificacion,
)

ROLES = ("admin", "analista_ti", "directordti", "auditor", "solicitante")
JSON = "application/json"


@pytest.fixture(autouse=True)
def _config(settings, tmp_path):
    settings.AGENTES_MLFLOW_HABILITADO = False
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def eventos(monkeypatch):
    publicados: list[dict] = []
    monkeypatch.setattr("api.endpoints.publicar_evento", lambda evento: publicados.append(evento))
    return publicados


def _post(client, url, datos=None, rol=None):
    extra = auth_de(rol) if rol else {}
    return client.post(url, data=json.dumps(datos or {}), content_type=JSON, **extra)


def _put(client, url, datos, rol=None):
    extra = auth_de(rol) if rol else {}
    return client.put(url, data=json.dumps(datos), content_type=JSON, **extra)


def _vobo(client, expediente_id, aprobado=True, observaciones="", rol="directordti"):
    return _post(client, f"/api/expedientes/{expediente_id}/visto-bueno",
                 {"aprobado": aprobado, "observaciones": observaciones}, rol=rol)


def _firmar(client, expediente_id, rol="analista_ti"):
    return client.post(f"/api/expedientes/{expediente_id}/firmar", **auth_de(rol))


def _texto_docx(contenido: bytes) -> str:
    doc = Document(io.BytesIO(contenido))
    return "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for f in t.rows for c in f.cells])


def guion_compra(area: str, bien: str, caracteristicas: list[tuple[str, str]]):
    """Modelo principal simulado para una compra genérica (sin marcas)."""

    def guion(rol: str, esquema, ctx: dict) -> dict:
        if rol == "agente_orquestador":
            return {"salida_de_escape": False, "area_tecnica": area, "bien_o_servicio": bien, "cantidad": 1,
                    "confianza": 0.9, "justificacion": "Clasificación de prueba."}
        if rol.startswith("agente_experto_"):
            return {"salida_de_escape": False, "titulo": bien, "descripcion_bien": bien, "cantidad": 1,
                    "caracteristicas": [{"caracteristica": c, "especificacion_minima": v} for c, v in caracteristicas],
                    "garantia": "Mínimo 12 meses", "condiciones_entrega": "Plazo de entrega de 45 días calendario"}
        if rol == "agente_gestor_insumos":
            return {"salida_de_escape": False, "codigo_insumo": ctx["candidatos"][0]["codigo_insumo"],
                    "justificacion": "Primer candidato (prueba)."}
        return _respuesta_por_defecto(rol, esquema, ctx)

    return guion


GUION_SOFTWARE = guion_compra("desarrollo_software", "Licenciamiento de suite ofimática y colaboración en la nube",
                              [("Usuarios", "Mínimo 200 usuarios"), ("Vigencia", "Mínimo 12 meses")])
GUION_HARDWARE = guion_compra("soporte_hardware", "Computadora portátil ejecutiva liviana",
                              [("Memoria RAM", "Mínimo 16 GB"), ("Almacenamiento", "Mínimo 512 GB SSD")])


def _expediente_por_agentes(codigo: str, guion) -> ExpedienteCompra:
    expediente = ExpedienteCompra.objects.create(codigo_expediente=codigo, unidad_requirente="Unidad de Prueba",
                                                 oficio_solicitud_texto="Oficio de prueba " * 5)
    ejecutar_grafo_especificacion(expediente, deps_mock(guion))
    expediente.refresh_from_db()
    return expediente


def _expediente_listo(codigo: str, categoria: str, insumo: CatalogoInsumo | None = None, **extra) -> ExpedienteCompra:
    """Borrador de agentes ya auditado, pendiente de firma técnica."""
    return ExpedienteCompra.objects.create(
        codigo_expediente=codigo, unidad_requirente="Unidad de Prueba", oficio_solicitud_texto="Oficio " * 10,
        area_tecnica="soporte_hardware", categoria_compra=categoria, insumo_asignado=insumo,
        borrador_especificacion_json={"titulo": "Bien de prueba", "caracteristicas": [
            {"caracteristica": "Memoria RAM", "especificacion_minima": "Mínimo 16 GB"}], "garantia": "12 meses"},
        auditoria_antisesgo_aprobada=True, estado=ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR, **extra,
    )


# =========================================================================== semilla de roles y usuarios
@pytest.mark.django_db
def test_semilla_crea_exactamente_5_roles_y_un_usuario_de_prueba_por_rol():
    assert sorted(Rol.objects.values_list("codigo", flat=True)) == sorted(ROLES)
    assert set(ROLES_BASE) == set(ROLES)
    for codigo in ROLES:
        rol = Rol.objects.get(codigo=codigo)
        assert rol.es_sistema and rol.permisos and set(rol.permisos) <= set(PERMISOS)
        assert list(rol.usuarios.values_list("username", flat=True)) == [codigo]
    # Idempotente: volver a sembrar no duplica.
    call_command("seed_datos_ti", verbosity=0)
    call_command("seed_datos_ti", verbosity=0)
    assert Rol.objects.count() == 5 and Usuario.objects.count() == 5
    assert Rol._meta.db_table == "roles" and Usuario._meta.db_table == "usuarios"


@pytest.mark.django_db
def test_permisos_clave_por_rol():
    permisos = {r.codigo: set(r.permisos) for r in Rol.objects.all()}
    assert {"usuarios.gestionar", "roles.gestionar", "rag.gestionar", "insumos.gestionar"} <= permisos["admin"]
    assert {"expedientes.crear", "expedientes.procesar", "expedientes.firmar", "insumos.gestionar",
            "justificaciones.gestionar", "plantillas.generar"} <= permisos["analista_ti"]
    assert "expedientes.visto_bueno" in permisos["directordti"]
    assert {"expedientes.ver_todos", "bitacora.verificar"} <= permisos["auditor"]
    assert permisos["solicitante"] == {"expedientes.crear", "expedientes.ver_propios"}
    # Firma técnica y Vo.Bo. pertenecen a un único rol cada uno.
    assert [c for c, p in permisos.items() if "expedientes.firmar" in p] == ["analista_ti"]
    assert [c for c, p in permisos.items() if "expedientes.visto_bueno" in p] == ["directordti"]


# =========================================================================== autenticación JWT
@pytest.mark.django_db
@pytest.mark.parametrize("rol", ROLES)
def test_login_y_me_para_cada_rol(anonimo, rol):
    r = _post(anonimo, "/api/auth/login", {"username": rol, "password": PASSWORD_PRUEBAS})
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert cuerpo["token_type"] == "bearer" and cuerpo["usuario"]["rol"] == rol
    me = anonimo.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {cuerpo['access_token']}")
    assert me.status_code == 200 and me.json()["username"] == rol
    assert set(me.json()["permisos"]) == set(ROLES_BASE[rol]["permisos"])
    assert Usuario.objects.get(username=rol).ultimo_acceso is not None


@pytest.mark.django_db
def test_login_rechaza_credenciales_invalidas_y_usuarios_inactivos(anonimo):
    assert _post(anonimo, "/api/auth/login", {"username": "auditor", "password": "incorrecta"}).status_code == 401
    assert _post(anonimo, "/api/auth/login", {"username": "no-existe", "password": "x"}).status_code == 401
    Usuario.objects.filter(username="auditor").update(activo=False)
    r = _post(anonimo, "/api/auth/login", {"username": "auditor", "password": PASSWORD_PRUEBAS})
    assert r.status_code == 401


@pytest.mark.django_db
def test_usuarios_de_prueba_sin_contrasena_usable_en_produccion(settings):
    settings.USUARIOS_PRUEBA_PASSWORD = ""
    settings.DEBUG = False
    assert password_usuarios_prueba() is None
    Usuario.objects.all().delete()
    sembrar_roles_y_usuarios(Rol, Usuario)
    assert Usuario.objects.count() == 5
    assert not any(u.check_password(settings.USUARIOS_PRUEBA_PASSWORD_DEV) for u in Usuario.objects.all())
    settings.DEBUG = True
    assert password_usuarios_prueba() == settings.USUARIOS_PRUEBA_PASSWORD_DEV
    settings.USUARIOS_PRUEBA_PASSWORD = "Clave.Desde.Entorno.2026"
    assert password_usuarios_prueba() == "Clave.Desde.Entorno.2026"


@pytest.mark.django_db
def test_endpoints_exigen_token_valido(anonimo):
    assert anonimo.get("/api/expedientes").status_code == 401
    assert anonimo.get("/api/auth/me").status_code == 401
    assert anonimo.get("/api/insumos").status_code == 401
    assert anonimo.get("/api/expedientes", HTTP_AUTHORIZATION="Bearer basura").status_code == 401
    assert anonimo.get("/api/health").status_code == 200  # salud pública

    usuario = Usuario.objects.get(username="auditor")
    expirado = jwt.encode({"sub": str(usuario.pk), "iss": "compras-ti-gobierno", "iat": 1, "exp": 2},
                          django_settings.JWT_SECRET, algorithm="HS256")
    assert anonimo.get("/api/expedientes", HTTP_AUTHORIZATION=f"Bearer {expirado}").status_code == 401
    falsificado = jwt.encode({"sub": str(usuario.pk), "iss": "compras-ti-gobierno", "iat": 1,
                              "exp": int((timezone.now() + timedelta(hours=1)).timestamp())},
                             "otra-clave-de-al-menos-32-bytes-xxxxxxxx", algorithm="HS256")
    assert anonimo.get("/api/expedientes", HTTP_AUTHORIZATION=f"Bearer {falsificado}").status_code == 401

    token = token_de("auditor")
    assert anonimo.get("/api/expedientes", HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 200
    Usuario.objects.filter(pk=usuario.pk).update(activo=False)  # desactivado ⇒ el token deja de valer
    assert anonimo.get("/api/expedientes", HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 401


# =========================================================================== matriz de acceso
@pytest.mark.django_db
@pytest.mark.parametrize("rol, esperado", [
    ("admin", 200), ("analista_ti", 403), ("directordti", 403), ("auditor", 403), ("solicitante", 403)])
def test_crud_usuarios_y_roles_solo_admin(client, rol, esperado):
    assert client.get("/api/usuarios", **auth_de(rol)).status_code == esperado
    assert client.get("/api/roles", **auth_de(rol)).status_code == esperado


@pytest.mark.django_db
@pytest.mark.parametrize("rol, esperado", [
    ("admin", 200), ("analista_ti", 200), ("directordti", 403), ("auditor", 403), ("solicitante", 403)])
def test_abc_insumos_solo_admin_y_analista(client, semilla, rol, esperado):
    assert client.get("/api/insumos", **auth_de(rol)).status_code == esperado
    assert client.get("/api/insumos/sugerencias", {"q": "laptop"}, **auth_de(rol)).status_code == esperado
    nuevo = {"codigo_insumo": f"79-{rol}", "nombre": "Cable de red categoría 6", "renglon_presupuestario": "298",
             "area_tecnica": "infraestructura_nube", "categoria_compra": "accesorios",
             "descripcion_tecnica": "Cable UTP categoría 6 de 3 metros con conectores RJ45."}
    assert _post(client, "/api/insumos", nuevo, rol=rol).status_code == (201 if esperado == 200 else 403)
    insumo = CatalogoInsumo.objects.get(codigo_insumo="70002")
    assert client.delete(f"/api/insumos/{insumo.pk}", **auth_de(rol)).status_code == esperado


@pytest.mark.django_db
@pytest.mark.parametrize("rol, esperado", [
    ("admin", 403), ("analista_ti", 202), ("directordti", 403), ("auditor", 403), ("solicitante", 202)])
def test_carga_de_oficio_por_rol(client, eventos, rol, esperado):
    r = client.post("/api/expedientes", {"unidad_requirente": "Unidad X", "texto_oficio": OFICIO_CON_MARCA},
                    **auth_de(rol))
    assert r.status_code == esperado
    if esperado == 202:
        assert ExpedienteCompra.objects.get(pk=r.json()["expediente_id"]).creado_por.username == rol


@pytest.mark.django_db
@pytest.mark.parametrize("rol, esperado", [
    ("admin", 200), ("analista_ti", 403), ("directordti", 403), ("auditor", 403), ("solicitante", 403)])
def test_abc_documentos_rag_solo_admin(client, rol, esperado):
    # El ciclo completo (alta → cambio → baja con purga de vectores) está en tests/test_v2_bloque_b.py.
    assert client.get("/api/rag/documentos", **auth_de(rol)).status_code == esperado
    alta = client.post("/api/rag/documentos", {"titulo": f"Guía de prueba {rol}", "tipo_documento": "guia_tecnica",
                                               "contenido_markdown": "# Guía\n" + "Requisito verificable. " * 5},
                       **auth_de(rol))
    assert alta.status_code == (201 if esperado == 200 else 403)
    assert client.get("/api/documentos-rag", **auth_de(rol)).status_code == 404  # ruta del Bloque A retirada


@pytest.mark.django_db
def test_solicitante_solo_consulta_sus_propios_expedientes(client, eventos):
    propio = client.post("/api/expedientes", {"unidad_requirente": "Unidad A", "texto_oficio": OFICIO_CON_MARCA},
                         **auth_de("solicitante")).json()["expediente_id"]
    ajeno = client.post("/api/expedientes", {"unidad_requirente": "Unidad B", "texto_oficio": OFICIO_CON_MARCA}
                        ).json()["expediente_id"]  # creado por analista_ti
    solicitante = auth_de("solicitante")
    assert [e["id"] for e in client.get("/api/expedientes", **solicitante).json()] == [propio]
    assert client.get(f"/api/expedientes/{propio}", **solicitante).json()["estado"] == "RECIBIDO"
    assert client.get(f"/api/expedientes/{ajeno}", **solicitante).status_code == 404
    assert client.get(f"/api/expedientes/{ajeno}/stream?max_segundos=1", **solicitante).status_code == 404
    assert client.get(f"/api/expedientes/{propio}/bitacora", **solicitante).status_code == 403
    # El resto de roles con consulta ve ambos.
    for rol in ("analista_ti", "directordti", "auditor", "admin"):
        ids = {e["id"] for e in client.get("/api/expedientes", **auth_de(rol)).json()}
        assert {propio, ajeno} <= ids


@pytest.mark.django_db
def test_stream_sse_acepta_token_por_query(anonimo, eventos):
    from django.test import Client

    exp_id = Client(**auth_de("solicitante")).post(
        "/api/expedientes", {"unidad_requirente": "X", "texto_oficio": OFICIO_CON_MARCA}).json()["expediente_id"]
    r = anonimo.get(f"/api/expedientes/{exp_id}/stream?max_segundos=1&token={token_de('solicitante')}")
    assert r.status_code == 200 and r["Content-Type"] == "text/event-stream"
    assert anonimo.get(f"/api/expedientes?token={token_de('solicitante')}").status_code == 401  # solo SSE/descargas


# =========================================================================== CRUD usuarios y roles
@pytest.mark.django_db
def test_admin_abc_de_usuarios(client, anonimo):
    admin = auth_de("admin")
    nuevo = {"username": "analista.dos", "nombre_completo": "Segunda Analista", "email": "analista2@ejemplo.gt",
             "password": "Clave.Segura.2026", "rol": "analista_ti"}
    r = _post(client, "/api/usuarios", nuevo, rol="admin")
    assert r.status_code == 201, r.content
    usuario_id = r.json()["id"]
    assert "password" not in r.json()
    assert _post(client, "/api/usuarios", nuevo, rol="admin").status_code == 409
    assert _post(client, "/api/usuarios", {**nuevo, "username": "debil", "password": "123"}, rol="admin").status_code == 400
    assert _post(client, "/api/usuarios", {**nuevo, "username": "x2", "rol": "inexistente"}, rol="admin").status_code == 400

    login = _post(anonimo, "/api/auth/login", {"username": "analista.dos", "password": "Clave.Segura.2026"})
    assert login.status_code == 200
    token_viejo = login.json()["access_token"]

    r = _put(client, f"/api/usuarios/{usuario_id}", {"rol": "auditor", "password": "Otra.Clave.Segura.2026"}, rol="admin")
    assert r.status_code == 200 and r.json()["rol"] == "auditor"
    # Cambiar la contraseña invalida los tokens emitidos antes.
    assert anonimo.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {token_viejo}").status_code == 401

    r = client.delete(f"/api/usuarios/{usuario_id}", **admin)
    assert r.status_code == 200 and r.json()["activo"] is False
    assert Usuario.objects.filter(pk=usuario_id).exists()  # baja lógica
    assert _post(anonimo, "/api/auth/login", {"username": "analista.dos",
                                              "password": "Otra.Clave.Segura.2026"}).status_code == 401
    yo = Usuario.objects.get(username="admin").pk
    assert client.delete(f"/api/usuarios/{yo}", **admin).status_code == 409
    assert _put(client, f"/api/usuarios/{yo}", {"rol": "auditor"}, rol="admin").status_code == 409


@pytest.mark.django_db
def test_admin_abc_de_roles_protege_los_roles_base(client):
    r = _post(client, "/api/roles", {"codigo": "consulta_ti", "nombre": "Consulta TI",
                                     "permisos": ["expedientes.ver_todos", "bitacora.ver"]}, rol="admin")
    assert r.status_code == 201, r.content
    rol_id = r.json()["id"]
    assert _post(client, "/api/roles", {"codigo": "consulta_ti", "nombre": "Duplicado"}, rol="admin").status_code == 409
    assert _post(client, "/api/roles", {"codigo": "firmante", "nombre": "Firmante",
                                        "permisos": ["expedientes.firmar"]}, rol="admin").status_code == 400
    assert _post(client, "/api/roles", {"codigo": "raro", "nombre": "Raro",
                                        "permisos": ["no.existe"]}, rol="admin").status_code == 400
    r = _put(client, f"/api/roles/{rol_id}", {"permisos": ["expedientes.ver_todos"]}, rol="admin")
    assert r.status_code == 200 and r.json()["permisos"] == ["expedientes.ver_todos"]

    base = Rol.objects.get(codigo="analista_ti")
    assert client.delete(f"/api/roles/{base.pk}", **auth_de("admin")).status_code == 409
    assert _put(client, f"/api/roles/{base.pk}", {"permisos": []}, rol="admin").status_code == 409
    assert _put(client, f"/api/roles/{base.pk}", {"descripcion": "Analista"}, rol="admin").status_code == 200

    # Un usuario con el rol personalizado obtiene exactamente sus permisos.
    _post(client, "/api/usuarios", {"username": "consulta1", "nombre_completo": "Persona Consulta",
                                    "password": "Clave.Segura.2026", "rol": "consulta_ti"}, rol="admin")
    assert client.get("/api/expedientes", **auth_de("consulta1")).status_code == 200
    assert client.get("/api/insumos", **auth_de("consulta1")).status_code == 403
    assert client.delete(f"/api/roles/{rol_id}", **auth_de("admin")).status_code == 409  # tiene usuarios
    Usuario.objects.filter(username="consulta1").delete()
    assert client.delete(f"/api/roles/{rol_id}", **auth_de("admin")).status_code == 204


# =========================================================================== firma técnica → visto bueno
def _ultimo_registro(expediente_id: int) -> BitacoraGobernanza:
    return BitacoraGobernanza.objects.filter(expediente_id=expediente_id).order_by("-paso_numero").first()


@pytest.mark.django_db
def test_secuencia_obligatoria_firma_analista_y_luego_visto_bueno_director(client, semilla):
    expediente = ExpedienteCompra.objects.create(codigo_expediente="EXP-V2-SEQ", unidad_requirente="Unidad de Redes",
                                                 oficio_solicitud_texto=OFICIO_CON_MARCA)
    ejecutar_grafo_especificacion(expediente, deps_mock(guion_principal_especificacion()))
    eid = expediente.pk

    # 1) Sin firma técnica no hay Vo.Bo.
    r = _vobo(client, eid)
    assert r.status_code == 409 and "firma técnica" in r.json()["detail"]
    # 2) Solo analista_ti firma; ningún otro rol.
    for rol in ("directordti", "auditor", "admin", "solicitante"):
        assert _firmar(client, eid, rol=rol).status_code == 403
    aprobar_justificacion_api(client, eid)  # v2 · Bloque B: el oficio nombra una marca
    r = _firmar(client, eid)
    assert r.status_code == 200, r.content
    firma = r.json()
    assert firma["estado"] == "pendiente_visto_bueno" and firma["firmado_por"] == "analista_ti"
    assert len(firma["hash_firma"]) == 64 and firma["integridad_bitacora"] is True
    assert _firmar(client, eid).status_code == 409  # ya firmado

    registro = _ultimo_registro(eid)
    analista = Usuario.objects.get(username="analista_ti")
    assert (registro.agente_rol, registro.fase, registro.accion) == ("analista_ti", "firma_tecnica", "firma_tecnica")
    assert registro.usuario_id == analista.pk and registro.rol_usuario == "analista_ti"
    assert registro.salida_estructurada["actor_humano"] == {
        "usuario_id": analista.pk, "username": "analista_ti", "nombre_completo": analista.nombre_completo,
        "rol": "analista_ti", "accion": "firma_tecnica"}
    assert registro.hash_actual == firma["hash_bitacora"]

    detalle = client.get(f"/api/expedientes/{eid}").json()
    assert detalle["firmado_por"]["username"] == "analista_ti" and detalle["visto_bueno_por"] is None
    assert eid in [e["id"] for e in client.get("/api/expedientes?bandeja=true", **auth_de("directordti")).json()]

    # 3) Solo directordti da el Vo.Bo.
    for rol in ("analista_ti", "auditor", "admin", "solicitante"):
        assert _vobo(client, eid, rol=rol).status_code == 403
    r = _vobo(client, eid, observaciones="Conforme.")
    assert r.status_code == 200, r.content
    vobo = r.json()
    assert vobo["estado"] == "aprobado" and vobo["visto_bueno_por"] == "directordti"
    assert len(vobo["hash_firma_director"]) == 64 and vobo["integridad_bitacora"] is True
    expediente.refresh_from_db()
    assert expediente.estado == "aprobado" and expediente.aprobado_por_director is True
    assert expediente.visto_bueno_por.username == "directordti" and expediente.fecha_visto_bueno is not None
    assert expediente.firmado_por.username == "analista_ti"

    registro = _ultimo_registro(eid)
    assert (registro.rol_usuario, registro.accion) == ("directordti", "visto_bueno_aprobado")
    assert registro.salida_estructurada["hash_firma_tecnica"] == firma["hash_firma"]
    assert BitacoraGobernanza.verificar_integridad_expediente(eid)
    assert _vobo(client, eid).status_code == 409  # ya aprobado

    # 4) Documento oficial habilitado.
    descarga = client.get(vobo["url_descarga"], **auth_de("auditor"))
    assert descarga.status_code == 200
    texto = _texto_docx(descarga.content)
    assert "72001" in texto and registro.hash_actual in texto and "Director(a) de TI de Pruebas" in texto


@pytest.mark.django_db
def test_director_devuelve_a_en_revision_y_el_analista_debe_firmar_de_nuevo(client, semilla):
    insumo = CatalogoInsumo.objects.get(codigo_insumo="70002")
    expediente = _expediente_listo("EXP-V2-DEV", "equipo_computo", insumo)
    eid = expediente.pk
    assert _firmar(client, eid).status_code == 200
    assert _vobo(client, eid, aprobado=False, observaciones="corto").status_code == 400
    obs = "Precisar la autonomía de batería mínima en horas."
    r = _vobo(client, eid, aprobado=False, observaciones=obs)
    assert r.status_code == 200 and r.json()["estado"] == "en_revision" and r.json()["url_descarga"] is None
    expediente.refresh_from_db()
    assert expediente.estado == "en_revision" and expediente.observaciones_visto_bueno == obs
    assert expediente.firmado_por is None and expediente.hash_firma == "" and not expediente.aprobado_por_director
    assert _ultimo_registro(eid).accion == "visto_bueno_devuelto"
    # Sin firma vigente no hay Vo.Bo.; el analista vuelve a firmar desde en_revision.
    assert _vobo(client, eid).status_code == 409
    assert _firmar(client, eid).status_code == 200
    assert _vobo(client, eid).json()["estado"] == "aprobado"
    acciones = list(BitacoraGobernanza.objects.filter(expediente_id=eid).values_list("accion", flat=True))
    assert acciones == ["firma_tecnica", "visto_bueno_devuelto", "firma_tecnica", "visto_bueno_aprobado"]
    assert BitacoraGobernanza.verificar_integridad_expediente(eid)


@pytest.mark.django_db
def test_vobo_bloqueado_si_el_borrador_cambia_tras_la_firma(client, semilla):
    expediente = _expediente_listo("EXP-V2-CAMBIO", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    assert _firmar(client, expediente.pk).status_code == 200
    borrador = {**expediente.borrador_especificacion_json, "garantia": "36 meses"}
    ExpedienteCompra.objects.filter(pk=expediente.pk).update(borrador_especificacion_json=borrador)
    r = _vobo(client, expediente.pk)
    assert r.status_code == 409 and "cambió" in r.json()["detail"]


@pytest.mark.django_db
def test_segregacion_de_funciones_y_firma_exige_condiciones(client, semilla):
    director = Usuario.objects.get(username="directordti")
    expediente = _expediente_listo("EXP-V2-SEG", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    assert _firmar(client, expediente.pk).status_code == 200
    ExpedienteCompra.objects.filter(pk=expediente.pk).update(firmado_por=director)  # misma persona
    assert "Segregación" in _vobo(client, expediente.pk).json()["detail"]

    escape = _expediente_listo("EXP-V2-ESC", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"),
                               salida_de_escape_activa=True)
    assert _firmar(client, escape.pk).status_code == 409
    recibido = _expediente_listo("EXP-V2-REC", "software_licencias")
    ExpedienteCompra.objects.filter(pk=recibido.pk).update(estado=ExpedienteCompra.Estado.EN_PROCESO_AGENTES)
    assert _firmar(client, recibido.pk).status_code == 409


@pytest.mark.django_db
def test_alterar_el_actor_humano_rompe_la_integridad(client, semilla):
    expediente = _expediente_listo("EXP-V2-TAMPER", "equipo_computo", CatalogoInsumo.objects.get(codigo_insumo="70002"))
    assert _firmar(client, expediente.pk).status_code == 200
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)
    # Atribuir la firma a otra persona por fuera del modelo append-only es detectable.
    BitacoraGobernanza.objects.filter(expediente=expediente).update(
        usuario=Usuario.objects.get(username="directordti"), rol_usuario="directordti")
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk) is False
    r = _vobo(client, expediente.pk)
    assert r.status_code == 409 and "íntegra" in r.json()["detail"]


# =========================================================================== ABC de insumos
@pytest.mark.django_db
def test_catalogo_semilla_es_gestionable_con_categoria(client, semilla):
    insumos = client.get("/api/insumos").json()
    assert len(insumos) == CatalogoInsumo.objects.count() == 26
    assert all(i["categoria_compra"] in CategoriaCompra.values for i in insumos)
    por_codigo = {i["codigo_insumo"]: i for i in insumos}
    assert por_codigo["72001"]["categoria_compra"] == "equipo_computo" and por_codigo["72001"]["codigo_obligatorio"]
    assert por_codigo["70006"]["categoria_compra"] == "accesorios"
    assert por_codigo["73001"]["categoria_compra"] == "software_licencias"
    assert not por_codigo["73003"]["codigo_obligatorio"]
    assert {i["codigo_insumo"] for i in client.get("/api/insumos?categoria=software_licencias").json()} == {
        "72002", "72004", "73001", "73002", "73004"}


@pytest.mark.django_db
def test_abc_completo_de_insumos(client, semilla):
    nuevo = {"codigo_insumo": "70100", "nombre": "Mouse óptico inalámbrico ergonómico", "renglon_presupuestario": "298",
             "area_tecnica": "soporte_hardware", "categoria_compra": "accesorios",
             "descripcion_tecnica": "Mouse óptico inalámbrico de 1600 dpi con receptor USB y diseño ergonómico.",
             "atributos_obligatorios": {"dpi_min": 1600}}
    r = _post(client, "/api/insumos", nuevo)
    assert r.status_code == 201, r.content
    insumo_id = r.json()["id"]
    assert r.json()["codigo_obligatorio"] is True
    assert CatalogoInsumo.objects.get(pk=insumo_id).embedding is not None
    assert _post(client, "/api/insumos", nuevo).status_code == 409
    assert _post(client, "/api/insumos", {**nuevo, "codigo_insumo": "70101", "categoria_compra": "otra"}).status_code == 422

    consulta = {"q": "mouse inalámbrico", "categoria": "accesorios"}
    sugeridos = client.get("/api/insumos/sugerencias", consulta).json()["sugerencias"]
    assert sugeridos[0]["codigo_insumo"] == "70100"

    r = _put(client, f"/api/insumos/{insumo_id}", {"nombre": "Mouse óptico inalámbrico", "renglon_presupuestario": "267"},
             rol="admin")
    assert r.status_code == 200 and r.json()["renglon_presupuestario"] == "267"
    assert client.get(f"/api/insumos/{insumo_id}").json()["nombre"] == "Mouse óptico inalámbrico"

    r = client.delete(f"/api/insumos/{insumo_id}")
    assert r.status_code == 200 and r.json()["activo"] is False
    assert "70100" not in {i["codigo_insumo"] for i in client.get("/api/insumos").json()}
    assert "70100" in {i["codigo_insumo"] for i in client.get("/api/insumos?incluir_bajas=true").json()}
    sugeridos = client.get("/api/insumos/sugerencias", consulta).json()["sugerencias"]
    assert "70100" not in [s["codigo_insumo"] for s in sugeridos]  # las bajas no se sugieren
    assert client.get("/api/insumos/999999").status_code == 404


@pytest.mark.django_db
def test_sugerencias_top5_con_descripcion_y_puntaje(client, semilla):
    r = client.get("/api/insumos/sugerencias", {"q": "laptop liviana para directores", "categoria": "equipo_computo"})
    assert r.status_code == 200
    cuerpo = r.json()
    sugerencias = cuerpo["sugerencias"]
    assert 1 <= len(sugerencias) <= 5 and cuerpo["codigo_obligatorio"] is True
    assert sugerencias[0]["codigo_insumo"] == "70002"
    assert all(s["categoria_compra"] == "equipo_computo" and s["descripcion_tecnica"] for s in sugerencias)
    puntajes = [s["puntaje"] for s in sugerencias]
    assert puntajes == sorted(puntajes, reverse=True) and all(0 <= p <= 1 for p in puntajes)

    software = client.get("/api/insumos/sugerencias",
                          {"q": "licencias de suite ofimática", "categoria": "software_licencias"}).json()
    assert software["sugerencias"][0]["codigo_insumo"] == "73001" and software["codigo_obligatorio"] is False
    assert len(client.get("/api/insumos/sugerencias", {"q": "equipo"}).json()["sugerencias"]) == 5
    assert client.get("/api/insumos/sugerencias", {"q": "laptop", "categoria": "muebles"}).status_code == 400
    assert client.get("/api/insumos/sugerencias", {"q": ""}).status_code == 400


# =========================================================================== regla condicional
@pytest.mark.parametrize("descripcion, area, categoria", [
    ("Firewall UTM de nueva generación para el perímetro de red", "ciberseguridad", "equipo_computo"),
    ("Computadora portátil ejecutiva liviana", "soporte_hardware", "equipo_computo"),
    ("Laptop con licencia de sistema operativo preinstalada", "soporte_hardware", "equipo_computo"),
    ("Teclado y mouse inalámbricos para estaciones de trabajo", "soporte_hardware", "accesorios"),
    ("Monitor LED de 24 pulgadas", "soporte_hardware", "accesorios"),
    ("Licenciamiento de suite ofimática y colaboración en la nube", "desarrollo_software", "software_licencias"),
    ("Licencias de antivirus EDR para 300 computadoras", "ciberseguridad", "software_licencias"),
    ("Servicio de desarrollo de software a la medida", "desarrollo_software", "desarrollo_servicios"),
    ("Servicio de mantenimiento preventivo de computadoras", "soporte_hardware", "desarrollo_servicios"),
    ("Plataforma de gestión documental", "desarrollo_software", "desarrollo_servicios"),  # por área
    ("Bien no descrito", "", "equipo_computo"),  # conservador ⇒ obligatorio
])
def test_clasificacion_de_categoria_de_compra(descripcion, area, categoria):
    r = herramientas.clasificar_categoria_compra(descripcion, area)
    assert r["categoria_compra"] == categoria
    assert r["codigo_insumo_obligatorio"] is (categoria in {"equipo_computo", "accesorios"})


def test_obligatoriedad_del_codigo_por_categoria():
    assert codigo_insumo_obligatorio("equipo_computo") and codigo_insumo_obligatorio("accesorios")
    assert not codigo_insumo_obligatorio("software_licencias") and not codigo_insumo_obligatorio("desarrollo_servicios")
    assert codigo_insumo_obligatorio("") and codigo_insumo_obligatorio(None)  # sin clasificar ⇒ obligatorio


@pytest.mark.django_db
def test_herramienta_mcp_no_bloquea_software_sin_codigo_pero_si_hardware(semilla):
    sin_coincidencia = "qwerty zxcvb asdfg"
    software = herramientas.buscar_codigo_insumo(sin_coincidencia, "desarrollo_software",
                                                 categoria_compra="software_licencias")
    assert software["codigo_recomendado"] is None and software["codigo_obligatorio"] is False
    assert software["requiere_revision_humana"] is False and "opcional" in software["motivo"]
    hardware = herramientas.buscar_codigo_insumo(sin_coincidencia, "soporte_hardware", categoria_compra="accesorios")
    assert hardware["codigo_obligatorio"] is True and hardware["requiere_revision_humana"] is True
    # Software con código aplicable: se recomienda igualmente.
    aplicable = herramientas.buscar_codigo_insumo("suite ofimática y colaboración en la nube", "desarrollo_software",
                                                  categoria_compra="software_licencias")
    assert aplicable["codigo_recomendado"] == "73001"
    assert herramientas.buscar_codigo_insumo("x", "soporte_hardware", categoria_compra="muebles")["error"]


@pytest.mark.django_db
def test_grafo_hardware_sin_codigo_activa_salida_de_escape():
    # Catálogo vacío (sin semilla): no existe código aplicable.
    expediente = _expediente_por_agentes("EXP-V2-HW", GUION_HARDWARE)
    assert expediente.categoria_compra == "equipo_computo"
    assert expediente.estado == ExpedienteCompra.Estado.ESCAPE_HUMANO and expediente.salida_de_escape_activa
    assert "código de insumo" in expediente.motivo_salida_escape
    gestor = BitacoraGobernanza.objects.get(expediente=expediente, agente_rol="agente_gestor_insumos")
    assert gestor.salida_estructurada["codigo_obligatorio"] is True
    assert BitacoraGobernanza.verificar_integridad_expediente(expediente.pk)


@pytest.mark.django_db
def test_grafo_software_sin_codigo_continua_y_se_firma(client):
    expediente = _expediente_por_agentes("EXP-V2-SW", GUION_SOFTWARE)
    assert expediente.categoria_compra == "software_licencias"
    assert expediente.estado == ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR
    assert not expediente.salida_de_escape_activa and expediente.insumo_asignado is None
    orquestador = BitacoraGobernanza.objects.get(expediente=expediente, agente_rol="agente_orquestador")
    assert orquestador.salida_estructurada["codigo_insumo_obligatorio"] is False
    gestor = BitacoraGobernanza.objects.get(expediente=expediente, agente_rol="agente_gestor_insumos")
    assert gestor.salida_estructurada["metodo"] == "no_aplica" and gestor.salida_estructurada["salida_de_escape"] is False

    assert _firmar(client, expediente.pk).status_code == 200  # el código es opcional
    vobo = _vobo(client, expediente.pk).json()
    assert vobo["estado"] == "aprobado"
    texto = _texto_docx(client.get(vobo["url_descarga"]).content)
    assert "No aplica" in texto


@pytest.mark.django_db
def test_grafo_software_con_codigo_aplicable_lo_asigna(semilla):
    expediente = _expediente_por_agentes("EXP-V2-SW2", GUION_SOFTWARE)
    assert expediente.categoria_compra == "software_licencias"
    assert expediente.insumo_asignado.codigo_insumo == "73001"
    assert expediente.estado == ExpedienteCompra.Estado.PENDIENTE_REVISION_DIRECTOR


@pytest.mark.django_db
def test_firma_de_hardware_exige_codigo_y_el_analista_lo_selecciona(client, semilla):
    hardware = _expediente_listo("EXP-V2-SEL", "accesorios")
    r = _firmar(client, hardware.pk)
    assert r.status_code == 409 and "exige código de insumo" in r.json()["detail"]
    assert _put(client, f"/api/expedientes/{hardware.pk}/insumo", {"codigo_insumo": None}).status_code == 409
    assert _put(client, f"/api/expedientes/{hardware.pk}/insumo", {"codigo_insumo": "NOEXISTE"}).status_code == 404
    assert _put(client, f"/api/expedientes/{hardware.pk}/insumo", {"codigo_insumo": "70006"},
                rol="auditor").status_code == 403
    r = _put(client, f"/api/expedientes/{hardware.pk}/insumo",
             {"codigo_insumo": "70006", "justificacion": "Monitor de 24 pulgadas"})
    assert r.status_code == 200 and r.json()["codigo_insumo"] == "70006"
    assert _ultimo_registro(hardware.pk).accion == "seleccion_insumo"
    assert _firmar(client, hardware.pk).status_code == 200
    # Tras la firma ya no se cambia el código.
    assert _put(client, f"/api/expedientes/{hardware.pk}/insumo", {"codigo_insumo": "70003"}).status_code == 409

    software = _expediente_listo("EXP-V2-SEL-SW", "desarrollo_servicios", CatalogoInsumo.objects.get(codigo_insumo="73003"))
    r = _put(client, f"/api/expedientes/{software.pk}/insumo", {"codigo_insumo": None, "justificacion": "No aplica"})
    assert r.status_code == 200 and r.json()["codigo_anterior"] == "73003" and r.json()["codigo_insumo"] is None
    assert _firmar(client, software.pk).status_code == 200
    assert BitacoraGobernanza.verificar_integridad_expediente(software.pk)
