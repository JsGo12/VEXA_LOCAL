"""Red privada: direcciones de escucha, detección de Tailscale y filtro de origen.

Política:
- Siempre se escucha en 127.0.0.1 (uso local y Electron).
- Con TAILSCALE_ENABLED=true se agrega un segundo listener SOLO en la IP de Tailscale del equipo
  (100.64.0.0/10). Nunca se usa 0.0.0.0 ni '::'.
- Defensa en profundidad: aunque el socket esté bien acotado, cada petición se rechaza si su IP de
  origen no es loopback o (con Tailscale activo) del rango de Tailscale.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path

from vexa.config import TAILSCALE_V4, TAILSCALE_V6, ConfigError, Settings, is_loopback_host, is_tailscale_address

LOGGER = logging.getLogger(__name__)
_WINDOWS_TAILSCALE = Path(r"C:\Program Files\Tailscale\tailscale.exe")


def tailscale_cli() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    return str(_WINDOWS_TAILSCALE) if _WINDOWS_TAILSCALE.is_file() else None


def detect_tailscale_ipv4(timeout: float = 5.0) -> str | None:
    """IP 100.x de este equipo según `tailscale ip -4` o, si no hay CLI (contenedor Docker que
    comparte la red de Tailscale), según la interfaz de Tailscale. No envía datos a ningún lado."""
    cli = tailscale_cli()
    if cli:
        try:
            out = subprocess.run([cli, "ip", "-4"], capture_output=True, text=True, timeout=timeout, check=False,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        for line in out.split():
            if is_tailscale_address(line):
                return line.strip()
    return tailscale_interface_ipv4()


TAILSCALE_DOWNLOAD_URL = "https://tailscale.com/download"
_BACKEND_STATES = {
    "Running": "activo",
    "NeedsLogin": "sin_sesion",
    "NeedsMachineAuth": "pendiente_aprobacion",
    "Stopped": "detenido",
    "Starting": "iniciando",
    "NoState": "iniciando",
}
TAILSCALE_HINTS = {
    "no_instalado": ("Tailscale no está instalado en este equipo. Descárgalo de " + TAILSCALE_DOWNLOAD_URL
                     + " (o ejecuta: winget install --id Tailscale.Tailscale) e inicia sesión con tu cuenta. "
                     "En Docker, revisa que el contenedor tailscale esté conectado."),
    "sin_sesion": ("Tailscale está instalado pero falta iniciar sesión: ejecuta `tailscale up` o usa el icono "
                   "de Tailscale en la bandeja de Windows."),
    "pendiente_aprobacion": ("Este equipo inició sesión en Tailscale pero espera que el administrador de la red "
                             "lo apruebe en la consola de Tailscale."),
    "detenido": ("Tailscale está detenido: ábrelo desde el menú Inicio o la bandeja (Connect), o ejecuta "
                 "`tailscale up`."),
    "iniciando": ("Tailscale todavía está iniciando o no logra conectarse. Espera unos segundos y vuelve a "
                  "intentar; si sigue así, revisa el icono de Tailscale en la bandeja."),
    "desconocido": "No se pudo consultar el estado de Tailscale; revisa que esté abierto y con la sesión iniciada.",
}


def _run_tailscale(cli: str, *args: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        done = subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return done.returncode, done.stdout


def tailscale_state(cli=tailscale_cli, run=_run_tailscale, interface=None) -> str:
    """Estado de Tailscale en este equipo: activo, sin_sesion, pendiente_aprobacion, detenido, iniciando,
    no_instalado o desconocido. Solo consulta el servicio local; no envía datos a ningún lado."""
    path = cli()
    if not path:
        # Sin CLI (p. ej. contenedor Docker que comparte la red de Tailscale): basta la interfaz.
        found = tailscale_interface_ipv4() if interface is None else interface
        return "activo" if found else "no_instalado"
    code, out = run(path, "status", "--json")
    if code != 0 and not out.strip():
        return "detenido"                      # el servicio local (tailscaled) no responde
    try:
        backend = json.loads(out).get("BackendState", "")
    except (ValueError, AttributeError):
        return "desconocido"
    return _BACKEND_STATES.get(backend, "desconocido")


def tailscale_hint(state: str) -> str:
    """Qué hacer, en lenguaje simple, para dejar Tailscale listo desde el estado dado."""
    return TAILSCALE_HINTS.get(state, TAILSCALE_HINTS["desconocido"])


def tailscale_interface_ipv4(interfaces=None) -> str | None:
    """IPv4 100.x de una interfaz llamada «tailscale…» (tailscale0 en Linux, «Tailscale» en Windows).

    Se exige el nombre de la interfaz además del rango: 100.64.0.0/10 también es el rango CGNAT de
    algunos proveedores, y escuchar ahí expondría VEXA a la red del proveedor."""
    if interfaces is None:
        try:
            import psutil
            interfaces = psutil.net_if_addrs()
        except Exception:
            return None
    for name, addrs in interfaces.items():
        if not str(name).lower().startswith("tailscale"):
            continue
        for addr in addrs:
            ip = getattr(addr, "address", "")
            if is_tailscale_address(ip) and ipaddress.ip_address(ip).version == 4:
                return ip
    return None


def listen_addresses(settings: Settings, detect=detect_tailscale_ipv4,
                     state=tailscale_state) -> list[tuple[str, int]]:
    """Pares (host, puerto) donde escuchará Waitress. Valida todo antes de abrir sockets."""
    if not is_loopback_host(settings.host):
        raise ConfigError("VEXA_HOST debe ser una dirección de loopback.")
    listeners = [(settings.host, settings.port)]
    if settings.tailscale_enabled:
        address = settings.tailscale_bind_address or detect()
        if not address:
            raise ConfigError(
                "TAILSCALE_ENABLED=true pero no se encontró la IP de Tailscale. " + tailscale_hint(state())
                + " Para usar VEXA solo en este equipo, pon TAILSCALE_ENABLED=false en el .env."
            )
        if not (is_tailscale_address(address) or is_loopback_host(address)):
            raise ConfigError("La dirección de Tailscale detectada no pertenece al rango privado de Tailscale.")
        pair = (address, settings.tailscale_port or settings.port)
        if pair not in listeners:
            listeners.append(pair)
    return listeners


def format_listen(listeners: Iterable[tuple[str, int]]) -> str:
    """Formato del parámetro `listen` de Waitress (IPv6 entre corchetes)."""
    parts = []
    for host, port in listeners:
        parts.append(f"[{host}]:{port}" if ":" in host else f"{host}:{port}")
    return " ".join(parts)


def trusted_hosts(settings: Settings, listeners: Iterable[tuple[str, int]]) -> list[str]:
    hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
    for host, _port in listeners:
        hosts.add(host)
    # Con `tailscale serve` (HTTPS) VEXA escucha solo en loopback, pero el navegador pide el nombre
    # MagicDNS: se acepta ese nombre aunque TAILSCALE_ENABLED sea false. No abre ninguna dirección nueva.
    if settings.tailscale_host:
        hosts.add(settings.tailscale_host)
        hosts.add(settings.tailscale_host.split(".")[0])
    return sorted(hosts)


class RemoteAddressFilter:
    """Middleware WSGI: responde 403 a orígenes fuera de loopback/Tailscale antes de llegar a Flask."""

    def __init__(self, wsgi_app, allow_tailscale: bool):
        self.wsgi_app = wsgi_app
        self.allow_tailscale = allow_tailscale

    def allowed(self, remote: str | None) -> bool:
        if not remote:
            return False
        try:
            ip = ipaddress.ip_address(remote.split("%")[0])
        except ValueError:
            return False
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if ip.is_loopback:
            return True
        return self.allow_tailscale and ip in (TAILSCALE_V4 if ip.version == 4 else TAILSCALE_V6)

    def __call__(self, environ, start_response):
        if not self.allowed(environ.get("REMOTE_ADDR")):
            LOGGER.warning("Conexión rechazada desde un origen no autorizado: %s", environ.get("REMOTE_ADDR"))
            start_response("403 Forbidden", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"Acceso denegado: VEXA solo acepta conexiones locales o de Tailscale."]
        return self.wsgi_app(environ, start_response)
