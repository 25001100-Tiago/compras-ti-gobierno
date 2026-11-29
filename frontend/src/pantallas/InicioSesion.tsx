import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "../api";
import { Alerta, Boton, Campo, Tarjeta, claseCampo } from "../componentes/ui";

/** Inicio de sesión (JWT). Roles: admin, analista_ti, directordti, auditor, solicitante. */
export function InicioSesion({ alIniciar, aviso }: { alIniciar: () => void; aviso?: string | null }) {
  const [usuario, setUsuario] = useState("");
  const [password, setPassword] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const enviar = async (e: FormEvent) => {
    e.preventDefault();
    setEnviando(true);
    setError(null);
    try {
      await api.iniciarSesion(usuario.trim(), password);
      alIniciar();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div className="mx-auto max-w-md">
      <Tarjeta titulo="Iniciar sesión">
        <form className="space-y-4" onSubmit={enviar}>
          {aviso && <Alerta tono="aviso" titulo={aviso} />}
          <Campo etiqueta="Usuario">
            <input className={claseCampo} value={usuario} onChange={(e) => setUsuario(e.target.value)} autoComplete="username" required />
          </Campo>
          <Campo etiqueta="Contraseña">
            <input type="password" className={claseCampo} value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password" required />
          </Campo>
          {error && <Alerta tono="error" titulo="No fue posible iniciar sesión">{error}</Alerta>}
          <Boton type="submit" disabled={enviando || !usuario.trim() || !password} className="w-full">
            {enviando ? "Verificando…" : "Ingresar"}
          </Boton>
        </form>
      </Tarjeta>
    </div>
  );
}
