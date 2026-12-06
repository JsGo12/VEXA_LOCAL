"""Pruebas unitarias de la red privada: listeners, hosts de confianza y filtro de origen."""
from vexa.security import network


def test_listen_format_brackets_ipv6():
    assert network.format_listen([("127.0.0.1", 5000), ("::1", 5001)]) == "127.0.0.1:5000 [::1]:5001"
    assert network.format_listen([]) == ""


def test_filter_accepts_loopback_in_every_form():
    filtro = network.RemoteAddressFilter(None, allow_tailscale=False)
    for remote in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        assert filtro.allowed(remote), remote
    for remote in (None, "", "no-es-ip", "192.168.1.5", "fe80::1%3"):
        assert not filtro.allowed(remote), remote


def test_filter_accepts_tailscale_only_when_enabled():
    assert not network.RemoteAddressFilter(None, allow_tailscale=False).allowed("100.100.1.1")
    filtro = network.RemoteAddressFilter(None, allow_tailscale=True)
    assert filtro.allowed("100.100.1.1")
    assert filtro.allowed("fd7a:115c:a1e0::5")
    assert not filtro.allowed("100.128.0.1")


def test_filter_answers_403_before_reaching_the_app():
    llamado = []
    filtro = network.RemoteAddressFilter(lambda env, start: llamado.append(True) or [b"ok"], False)
    estados = []
    cuerpo = filtro({"REMOTE_ADDR": "8.8.8.8"}, lambda status, headers: estados.append(status))
    assert estados == ["403 Forbidden"] and not llamado
    assert b"Acceso denegado" in cuerpo[0]


def test_tailscale_interface_requires_its_name():
    from types import SimpleNamespace
    addr = [SimpleNamespace(address="100.70.0.1")]
    assert network.tailscale_interface_ipv4({"eth0": addr}) is None
    assert network.tailscale_interface_ipv4({"Tailscale": addr}) == "100.70.0.1"
    assert network.tailscale_interface_ipv4({"tailscale0": [SimpleNamespace(address="fd7a:115c:a1e0::1")]}) is None


def test_trusted_hosts_include_magicdns_name():
    settings = network.Settings(tailscale_host="vexa.tail1234.ts.net")
    hosts = network.trusted_hosts(settings, [("127.0.0.1", 5000)])
    assert {"vexa.tail1234.ts.net", "vexa", "localhost", "127.0.0.1"} <= set(hosts)


def _state(backend_json=None, code=0, cli="tailscale", interface=None):
    return network.tailscale_state(cli=lambda: cli, run=lambda *_a: (code, backend_json or ""), interface=interface)


def test_tailscale_state_reads_the_local_backend_state():
    assert _state('{"BackendState": "Running"}') == "activo"
    assert _state('{"BackendState": "NeedsLogin"}') == "sin_sesion"
    assert _state('{"BackendState": "NeedsMachineAuth"}') == "pendiente_aprobacion"
    assert _state('{"BackendState": "Stopped"}') == "detenido"
    assert _state('{"BackendState": "NoState"}') == "iniciando"
    assert _state('{"BackendState": "Algo nuevo"}') == "desconocido"
    assert _state("no es json") == "desconocido"
    assert _state(code=1) == "detenido"                     # el servicio local no responde


def test_tailscale_state_without_cli_uses_the_interface():
    assert _state(cli=None, interface="100.70.0.1") == "activo"     # Docker: sin CLI, con interfaz
    assert _state(cli=None, interface="") == "no_instalado"


def test_every_tailscale_state_has_a_plain_hint():
    for state in ("no_instalado", "sin_sesion", "pendiente_aprobacion", "detenido", "iniciando", "desconocido"):
        assert network.tailscale_hint(state) != network.tailscale_hint("otro") or state == "desconocido"
    assert "tailscale.com/download" in network.tailscale_hint("no_instalado")
    assert "tailscale up" in network.tailscale_hint("sin_sesion")
