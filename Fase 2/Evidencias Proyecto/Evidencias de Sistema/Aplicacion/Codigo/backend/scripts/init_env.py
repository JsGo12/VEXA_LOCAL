"""Crea `Codigo/.env` a partir de `.env.example` de forma segura y explícita.

    python backend\\scripts\\init_env.py                       # crea .env si no existe
    python backend\\scripts\\init_env.py --generate-secret-key # además genera VEXA_SECRET_KEY
    python backend\\scripts\\init_env.py --tailscale si        # activa Tailscale sin preguntar
    python backend\\scripts\\init_env.py --tailscale no        # deja Tailscale desactivado sin preguntar

- Nunca sobrescribe un `.env` existente (para cambiarlo, edítalo a mano).
- Nunca imprime secretos.
- No toca la clave de cifrado de documentos (`vault.key`): esa la crea y protege VEXA con DPAPI.
- Sin --generate-secret-key, VEXA_SECRET_KEY queda vacía y VEXA usa `web_secret.key` cifrada con
  DPAPI, que es la opción recomendada en Windows (el .env queda en texto plano en el disco).
- Tailscale (`--tailscale auto`, por defecto): en una terminal, si este equipo tiene Tailscale con
  sesión iniciada, muestra su IP y pregunta si se activa el acceso remoto (por defecto, no). Si no
  está listo, pregunta si se quiere usar y, con permiso en cada paso, lo instala con winget y abre el
  inicio de sesión (`tailscale up`). Sin terminal no pregunta ni instala nada y lo deja desactivado.
  Solo escribe TAILSCALE_ENABLED=true: la IP queda vacía para que VEXA la detecte en cada arranque.
"""
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # Codigo/backend

PROJECT = Path(__file__).resolve().parents[2]


def detectar_tailscale() -> str | None:
    """IP 100.x de Tailscale de este equipo, o None si no está instalado o sin sesión iniciada."""
    from vexa.security.network import detect_tailscale_ipv4
    return detect_tailscale_ipv4()


def estado_tailscale() -> str:
    from vexa.security.network import tailscale_state
    return tailscale_state()


def aviso_tailscale(estado: str) -> str:
    from vexa.security.network import tailscale_hint
    return tailscale_hint(estado)


def instalar_tailscale() -> bool:
    """Instala Tailscale con winget (instalador oficial). Windows pide permiso de administrador."""
    from vexa.security.network import TAILSCALE_DOWNLOAD_URL
    winget = shutil.which("winget") if sys.platform == "win32" else None
    if not winget:
        print(f"No se puede instalar automáticamente en este equipo. Descarga Tailscale de "
              f"{TAILSCALE_DOWNLOAD_URL}, instálalo y vuelve a ejecutar este script.")
        return False
    print("Instalando Tailscale con winget (Windows pedirá permiso de administrador)...")
    try:
        done = subprocess.run([winget, "install", "--id", "Tailscale.Tailscale", "--exact", "--source", "winget",
                               "--accept-package-agreements", "--accept-source-agreements"],
                              timeout=15 * 60, check=False)
    except (OSError, subprocess.SubprocessError):
        done = None
    if done is None or done.returncode != 0:
        print(f"La instalación no terminó bien. Puedes instalarlo a mano desde {TAILSCALE_DOWNLOAD_URL}.")
        return False
    return True


def iniciar_sesion_tailscale() -> bool:
    """Ejecuta `tailscale up`, que abre el navegador para iniciar sesión, y espera a que termine."""
    from vexa.security.network import tailscale_cli
    cli = tailscale_cli()
    if not cli:
        return False
    print("Se abrirá el navegador para iniciar sesión en Tailscale. Si no se abre, copia el enlace que "
          "aparece abajo. Este script espera hasta que termines (máximo 5 minutos).")
    try:
        done = subprocess.run([cli, "up"], timeout=5 * 60, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def esperar_ip(intentos: int = 15, pausa: float = 2.0) -> str | None:
    """Tailscale tarda unos segundos en tener IP tras instalarse o iniciar sesión."""
    for intento in range(intentos):
        ip = detectar_tailscale()
        if ip:
            return ip
        if intento < intentos - 1:
            time.sleep(pausa)
    return None


def preguntar(texto: str) -> bool:
    try:
        respuesta = input(texto)
    except EOFError:  # entrada cerrada (en Windows, NUL cuenta como terminal): se toma como «no»
        print()
        respuesta = ""
    return respuesta.strip().lower() in {"s", "si", "sí", "y", "yes"}


def preparar_tailscale() -> str | None:
    """Guía la instalación y el inicio de sesión de Tailscale, preguntando antes de cada paso.
    Devuelve la IP 100.x si al final Tailscale quedó listo, o None."""
    estado = estado_tailscale()
    if estado == "no_instalado":
        if not preguntar("Tailscale no está instalado. ¿Instalarlo ahora? [s/N]: ") or not instalar_tailscale():
            print(aviso_tailscale("no_instalado"))
            return None
        estado = estado_tailscale()
        if estado == "iniciando" and esperar_ip(intentos=5):
            estado = "activo"
    if estado == "pendiente_aprobacion":
        print(aviso_tailscale(estado))
        return None
    if estado in {"sin_sesion", "detenido", "iniciando", "desconocido"}:
        if not preguntar("Falta iniciar sesión en Tailscale con tu cuenta. ¿Hacerlo ahora? [s/N]: "):
            print(aviso_tailscale(estado))
            return None
        if not iniciar_sesion_tailscale():
            print("No se completó el inicio de sesión. " + aviso_tailscale(estado_tailscale()))
            return None
    ip = esperar_ip()
    if not ip:
        print(aviso_tailscale(estado_tailscale()))
    return ip


def build_env(example: str, generate_secret: bool, tailscale: bool = False) -> str:
    def fill(line: str) -> str:
        if generate_secret and line.startswith("VEXA_SECRET_KEY="):
            return "VEXA_SECRET_KEY=" + secrets.token_urlsafe(48)
        if tailscale and line.startswith("TAILSCALE_ENABLED="):
            return "TAILSCALE_ENABLED=true"
        return line

    return "\n".join(fill(line) for line in example.splitlines()) + "\n"


def decidir_tailscale(modo: str, interactivo: bool) -> bool:
    """Devuelve si se activa Tailscale en el .env nuevo, según `--tailscale` y la terminal."""
    if modo == "no":
        return False
    if modo == "si":
        ip = detectar_tailscale() or (preparar_tailscale() if interactivo else None)
        if not ip:
            print("Aviso: Tailscale queda activado en el .env, pero VEXA no arrancará hasta que esté "
                  "listo. " + ("" if interactivo else aviso_tailscale(estado_tailscale())))
        return True
    if not interactivo:
        print("Tailscale queda desactivado. Para el acceso remoto usa --tailscale si o edita "
              "TAILSCALE_ENABLED en el .env.")
        return False
    ip = detectar_tailscale()
    if ip:
        return preguntar(f"Tailscale está activo en este equipo ({ip}). ¿Permitir el acceso a VEXA "
                         "desde otros equipos de tu red Tailscale? [s/N]: ")
    if not preguntar("¿Quieres usar VEXA desde otros equipos con Tailscale (red privada)? [s/N]: "):
        print("Acceso remoto desactivado: VEXA se usará solo en este equipo.")
        return False
    if preparar_tailscale():
        return True
    print("El acceso remoto queda desactivado por ahora. Cuando Tailscale esté listo, pon "
          "TAILSCALE_ENABLED=true en el .env. Ver docs/tailscale.md.")
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Inicializa el archivo .env de VEXA")
    parser.add_argument("--generate-secret-key", action="store_true",
                        help="generar VEXA_SECRET_KEY (útil fuera de Windows, sin DPAPI)")
    parser.add_argument("--tailscale", choices=["auto", "si", "no"], default="auto",
                        help="auto: preguntar si se detecta Tailscale (por defecto); si/no: sin preguntar")
    parser.add_argument("--target", type=Path, default=PROJECT / ".env")
    args = parser.parse_args(argv)
    example = PROJECT / ".env.example"
    if args.target.exists():
        print(f"{args.target} ya existe; no se modifica.")
        return 0
    tailscale = decidir_tailscale(args.tailscale, sys.stdin.isatty())
    content = build_env(example.read_text(encoding="utf-8"), args.generate_secret_key, tailscale)
    fd = os.open(args.target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    print(f"Creado {args.target}" + (" con una VEXA_SECRET_KEY nueva." if args.generate_secret_key else "."))
    if tailscale:
        print("Acceso por Tailscale activado; la IP se detecta sola en cada arranque.")
    print("Revisa los valores y no lo subas a Git (está en .gitignore).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
