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
  sesión iniciada, muestra su IP y pregunta si se activa el acceso remoto (por defecto, no). Sin
  terminal no pregunta y lo deja desactivado. Solo escribe TAILSCALE_ENABLED=true: la IP queda vacía
  para que VEXA la detecte en cada arranque y siga funcionando si cambia.
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # Codigo/backend

PROJECT = Path(__file__).resolve().parents[2]


def detectar_tailscale() -> str | None:
    """IP 100.x de Tailscale de este equipo, o None si no está instalado o sin sesión iniciada."""
    from vexa.security.network import detect_tailscale_ipv4
    return detect_tailscale_ipv4()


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
        if not detectar_tailscale():
            print("Aviso: no se encontró la IP de Tailscale en este equipo. VEXA no arrancará hasta "
                  "que Tailscale esté instalado y con la sesión iniciada.")
        return True
    if not interactivo:
        print("Tailscale queda desactivado. Para el acceso remoto usa --tailscale si o edita "
              "TAILSCALE_ENABLED en el .env.")
        return False
    ip = detectar_tailscale()
    if not ip:
        print("No se encontró Tailscale con sesión iniciada: el acceso remoto queda desactivado "
              "(solo este equipo). Ver docs/tailscale.md.")
        return False
    try:
        respuesta = input(f"Tailscale está activo en este equipo ({ip}). ¿Permitir el acceso a VEXA "
                          "desde otros equipos de tu red Tailscale? [s/N]: ")
    except EOFError:  # entrada cerrada (en Windows, NUL cuenta como terminal): se toma como «no»
        print()
        respuesta = ""
    return respuesta.strip().lower() in {"s", "si", "sí", "y", "yes"}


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
