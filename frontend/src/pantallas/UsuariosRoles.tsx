import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, sesionActual, type RolAdmin, type UsuarioAdmin } from "../api";
import { Alerta, Boton, Campo, Insignia, Tarjeta, claseCampo } from "../componentes/ui";
import { fechaCorta } from "../dominio";

type Permiso = { codigo: string; descripcion: string; reservado: boolean };

/** Administración de usuarios y roles (/api/usuarios, /api/roles; rol admin). */
export function UsuariosRoles() {
  const [usuarios, setUsuarios] = useState<UsuarioAdmin[]>([]);
  const [roles, setRoles] = useState<RolAdmin[]>([]);
  const [permisos, setPermisos] = useState<Permiso[]>([]);
  const [editarUsuario, setEditarUsuario] = useState<UsuarioAdmin | null>(null);
  const [editarRol, setEditarRol] = useState<RolAdmin | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cargar = useCallback(() => {
    Promise.all([api.usuarios(), api.roles(), api.permisos()])
      .then(([u, r, p]) => { setUsuarios(u); setRoles(r); setPermisos(p); })
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(cargar, [cargar]);

  const accion = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      cargar();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const yo = sesionActual()?.usuario.id;

  return (
    <div className="space-y-6">
      {error && <Alerta tono="error" titulo="Operación rechazada">{error}</Alerta>}
      <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
        <Tarjeta titulo="Usuarios">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr><th className="py-2 pr-3 font-medium">Usuario</th><th className="py-2 pr-3 font-medium">Rol</th>
                  <th className="py-2 pr-3 font-medium">Estado</th><th className="py-2 pr-3 font-medium">Último acceso</th><th /></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {usuarios.map((u) => (
                  <tr key={u.id} className={u.activo ? "" : "opacity-50"}>
                    <td className="py-2 pr-3"><span className="font-medium text-slate-900">{u.nombre_completo}</span>
                      <span className="block text-xs text-slate-500">{u.username}{u.email && ` · ${u.email}`}</span></td>
                    <td className="py-2 pr-3">{u.rol}</td>
                    <td className="py-2 pr-3">
                      <Insignia className={u.activo ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-slate-100 text-slate-600 ring-slate-200"}>
                        {u.activo ? "Activo" : "Inactivo"}
                      </Insignia>
                    </td>
                    <td className="py-2 pr-3 text-xs text-slate-500">{fechaCorta(u.ultimo_acceso ?? null)}</td>
                    <td className="space-x-3 py-2 text-right text-xs whitespace-nowrap">
                      <button className="text-blue-900 underline" onClick={() => setEditarUsuario(u)}>Editar</button>
                      {u.activo && u.id !== yo && (
                        <button className="text-orange-800 underline" onClick={() => accion(() => api.bajaUsuario(u.id))}>Desactivar</button>
                      )}
                      {!u.activo && <button className="text-blue-900 underline" onClick={() => accion(() => api.editarUsuario(u.id, { activo: true }))}>Reactivar</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Tarjeta>
        <FormularioUsuario key={editarUsuario?.id ?? "nuevo"} usuario={editarUsuario} roles={roles}
          alGuardar={() => { setEditarUsuario(null); cargar(); }} alCancelar={() => setEditarUsuario(null)} />
      </div>

      <div className="grid gap-6 xl:grid-cols-[1fr_24rem]">
        <Tarjeta titulo="Roles y permisos">
          <ul className="divide-y divide-slate-100">
            {roles.map((r) => (
              <li key={r.id} className="py-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="text-sm"><span className="font-semibold text-slate-900">{r.nombre}</span>
                    <code className="ml-2 text-xs text-slate-500">{r.codigo}</code>
                    {r.es_sistema && <Insignia className="ml-2 bg-slate-100 text-slate-700 ring-slate-200">Rol base</Insignia>}
                    <span className="ml-2 text-xs text-slate-500">{r.usuarios} usuario(s)</span></p>
                  {!r.es_sistema && (
                    <span className="space-x-3 text-xs">
                      <button className="text-blue-900 underline" onClick={() => setEditarRol(r)}>Editar</button>
                      <button className="text-orange-800 underline" onClick={() => accion(() => api.bajaRol(r.id))}>Eliminar</button>
                    </span>
                  )}
                </div>
                <p className="mt-1 text-xs text-slate-600">{r.descripcion}</p>
                <p className="mt-1 flex flex-wrap gap-1">
                  {r.permisos.map((p) => <code key={p} className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700">{p}</code>)}
                </p>
              </li>
            ))}
          </ul>
        </Tarjeta>
        <FormularioRol key={editarRol?.id ?? "nuevo-rol"} rol={editarRol} permisos={permisos}
          alGuardar={() => { setEditarRol(null); cargar(); }} alCancelar={() => setEditarRol(null)} />
      </div>
    </div>
  );
}

function FormularioUsuario({ usuario, roles, alGuardar, alCancelar }: {
  usuario: UsuarioAdmin | null; roles: RolAdmin[]; alGuardar: () => void; alCancelar: () => void;
}) {
  const [username, setUsername] = useState(usuario?.username ?? "");
  const [nombre, setNombre] = useState(usuario?.nombre_completo ?? "");
  const [email, setEmail] = useState(usuario?.email ?? "");
  const [rol, setRol] = useState(usuario?.rol ?? "solicitante");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (usuario) await api.editarUsuario(usuario.id, { nombre_completo: nombre, email, rol, ...(password ? { password } : {}) });
      else await api.crearUsuario({ username, nombre_completo: nombre, email, password, rol });
      alGuardar();
    } catch (err) {
      setError((err as Error).message);
    }
  };
  return (
    <form onSubmit={enviar}>
      <Tarjeta titulo={usuario ? `Editar ${usuario.username}` : "Nuevo usuario"}>
        <div className="space-y-3">
          {!usuario && <Campo etiqueta="Usuario"><input required className={claseCampo} value={username} onChange={(e) => setUsername(e.target.value)} /></Campo>}
          <Campo etiqueta="Nombre completo"><input required className={claseCampo} value={nombre} onChange={(e) => setNombre(e.target.value)} /></Campo>
          <Campo etiqueta="Correo"><input type="email" className={claseCampo} value={email} onChange={(e) => setEmail(e.target.value)} /></Campo>
          <Campo etiqueta="Rol">
            <select className={claseCampo} value={rol} onChange={(e) => setRol(e.target.value)}>
              {roles.map((r) => <option key={r.codigo} value={r.codigo}>{r.nombre} ({r.codigo})</option>)}
            </select>
          </Campo>
          <Campo etiqueta={usuario ? "Nueva contraseña (opcional)" : "Contraseña"} ayuda="Cambiarla invalida las sesiones abiertas del usuario.">
            <input type="password" required={!usuario} autoComplete="new-password" className={claseCampo} value={password} onChange={(e) => setPassword(e.target.value)} />
          </Campo>
          <div className="flex gap-3">
            <Boton type="submit">{usuario ? "Guardar" : "Crear usuario"}</Boton>
            {usuario && <Boton type="button" variante="secundario" onClick={alCancelar}>Cancelar</Boton>}
          </div>
          {error && <Alerta tono="error" titulo="No se guardó">{error}</Alerta>}
        </div>
      </Tarjeta>
    </form>
  );
}

function FormularioRol({ rol, permisos, alGuardar, alCancelar }: {
  rol: RolAdmin | null; permisos: Permiso[]; alGuardar: () => void; alCancelar: () => void;
}) {
  const [codigo, setCodigo] = useState(rol?.codigo ?? "");
  const [nombre, setNombre] = useState(rol?.nombre ?? "");
  const [descripcion, setDescripcion] = useState(rol?.descripcion ?? "");
  const [elegidos, setElegidos] = useState<string[]>(rol?.permisos ?? []);
  const [error, setError] = useState<string | null>(null);

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (rol) await api.editarRol(rol.id, { nombre, descripcion, permisos: elegidos });
      else await api.crearRol({ codigo, nombre, descripcion, permisos: elegidos });
      alGuardar();
    } catch (err) {
      setError((err as Error).message);
    }
  };
  return (
    <form onSubmit={enviar}>
      <Tarjeta titulo={rol ? `Editar rol ${rol.codigo}` : "Nuevo rol personalizado"}>
        <div className="space-y-3">
          {!rol && <Campo etiqueta="Código"><input required className={claseCampo} value={codigo} onChange={(e) => setCodigo(e.target.value)} /></Campo>}
          <Campo etiqueta="Nombre"><input required className={claseCampo} value={nombre} onChange={(e) => setNombre(e.target.value)} /></Campo>
          <Campo etiqueta="Descripción"><input className={claseCampo} value={descripcion} onChange={(e) => setDescripcion(e.target.value)} /></Campo>
          <fieldset className="max-h-64 space-y-1 overflow-auto rounded-md p-2 ring-1 ring-slate-200">
            <legend className="px-1 text-xs font-medium text-slate-600">Permisos (la firma técnica y el Vo.Bo. son exclusivos de los roles base)</legend>
            {permisos.filter((p) => !p.reservado).map((p) => (
              <label key={p.codigo} className="flex items-start gap-2 text-xs text-slate-700">
                <input type="checkbox" className="mt-0.5" checked={elegidos.includes(p.codigo)}
                  onChange={(e) => setElegidos(e.target.checked ? [...elegidos, p.codigo] : elegidos.filter((x) => x !== p.codigo))} />
                <span><code>{p.codigo}</code> — {p.descripcion}</span>
              </label>
            ))}
          </fieldset>
          <div className="flex gap-3">
            <Boton type="submit">{rol ? "Guardar" : "Crear rol"}</Boton>
            {rol && <Boton type="button" variante="secundario" onClick={alCancelar}>Cancelar</Boton>}
          </div>
          {error && <Alerta tono="error" titulo="No se guardó">{error}</Alerta>}
        </div>
      </Tarjeta>
    </form>
  );
}
