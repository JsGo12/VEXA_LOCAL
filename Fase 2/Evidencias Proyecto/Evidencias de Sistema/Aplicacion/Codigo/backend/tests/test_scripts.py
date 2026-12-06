"""Scripts de línea de comandos del servidor: init_env.py y clave_recuperacion.py."""
import clave_recuperacion
import init_env
import pytest

from helpers import _web_app
from vexa.security import recovery, vault


def test_build_env_only_fills_the_secret_when_asked():
    example = "VEXA_ENV=production\nVEXA_SECRET_KEY=\nVEXA_PORT=5000"
    assert init_env.build_env(example, False) == example + "\n"
    filled = init_env.build_env(example, True).splitlines()
    assert filled[0] == "VEXA_ENV=production" and filled[2] == "VEXA_PORT=5000"
    assert filled[1].startswith("VEXA_SECRET_KEY=") and len(filled[1]) > len("VEXA_SECRET_KEY=") + 40


def test_init_env_creates_the_file_once_and_never_overwrites(tmp_path):
    target = tmp_path / ".env"
    assert init_env.main(["--target", str(target)]) == 0
    created = target.read_text(encoding="utf-8")
    assert "VEXA_HOST=" in created
    target.write_text("VEXA_PORT=5200\n", encoding="utf-8")       # valores del administrador
    assert init_env.main(["--target", str(target), "--generate-secret-key"]) == 0
    assert target.read_text(encoding="utf-8") == "VEXA_PORT=5200\n"


def test_build_env_enables_tailscale_but_leaves_the_ip_for_detection():
    example = "TAILSCALE_ENABLED=false\nTAILSCALE_BIND_ADDRESS=\nVEXA_PORT=5000"
    assert init_env.build_env(example, False, tailscale=False) == example + "\n"
    filled = init_env.build_env(example, False, tailscale=True).splitlines()
    assert filled == ["TAILSCALE_ENABLED=true", "TAILSCALE_BIND_ADDRESS=", "VEXA_PORT=5000"]


def _ts_enabled(target):
    lines = target.read_text(encoding="utf-8").splitlines()
    return next(line for line in lines if line.startswith("TAILSCALE_ENABLED="))


@pytest.mark.parametrize("answer, expected", [("s", "true"), ("", "false"), ("n", "false")])
def test_init_env_asks_about_tailscale_when_it_is_detected(tmp_path, monkeypatch, answer, expected):
    monkeypatch.setattr(init_env, "detectar_tailscale", lambda: "100.101.102.103")
    monkeypatch.setattr(init_env.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    target = tmp_path / ".env"
    assert init_env.main(["--target", str(target)]) == 0
    assert _ts_enabled(target) == f"TAILSCALE_ENABLED={expected}"
    assert "100.101.102.103" not in target.read_text(encoding="utf-8")   # la IP no se fija


def test_init_env_treats_closed_input_as_no(tmp_path, monkeypatch):
    def closed(_prompt):
        raise EOFError
    monkeypatch.setattr(init_env, "detectar_tailscale", lambda: "100.101.102.103")
    monkeypatch.setattr(init_env.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", closed)
    assert init_env.main(["--target", str(tmp_path / ".env")]) == 0
    assert _ts_enabled(tmp_path / ".env") == "TAILSCALE_ENABLED=false"


class FakeTailscale:
    """Simula Tailscale, winget y las respuestas del usuario; registra qué se instaló o abrió."""

    def __init__(self, monkeypatch, *, estados=("activo",), ips=(None,), respuestas=(), instala=True,
                 sesion=True, tty=True):
        self.estados, self.ips, self.respuestas = list(estados), list(ips), list(respuestas)
        self.instala, self.sesion, self.acciones, self.preguntas = instala, sesion, [], []
        monkeypatch.setattr(init_env, "estado_tailscale", lambda: self._next(self.estados))
        monkeypatch.setattr(init_env, "detectar_tailscale", lambda: self._next(self.ips))
        monkeypatch.setattr(init_env, "instalar_tailscale", lambda: self._accion("instalar", self.instala))
        monkeypatch.setattr(init_env, "iniciar_sesion_tailscale", lambda: self._accion("sesion", self.sesion))
        monkeypatch.setattr(init_env.time, "sleep", lambda _s: None)
        monkeypatch.setattr(init_env.sys.stdin, "isatty", lambda: tty, raising=False)
        monkeypatch.setattr("builtins.input", self._input)

    @staticmethod
    def _next(values):
        return values.pop(0) if len(values) > 1 else values[0]       # el último valor se repite

    def _accion(self, nombre, resultado):
        self.acciones.append(nombre)
        return resultado

    def _input(self, prompt):
        if not self.respuestas:
            raise AssertionError(f"pregunta inesperada: {prompt}")
        self.preguntas.append(prompt)
        return self.respuestas.pop(0)


def test_init_env_without_a_terminal_never_asks_nor_installs(tmp_path, monkeypatch):
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=[None], tty=False)
    assert init_env.main(["--target", str(tmp_path / ".env")]) == 0
    assert _ts_enabled(tmp_path / ".env") == "TAILSCALE_ENABLED=false"
    assert fake.acciones == []


def test_init_env_declining_remote_access_installs_nothing(tmp_path, monkeypatch):
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=[None], respuestas=[""])
    assert init_env.main(["--target", str(tmp_path / ".env")]) == 0
    assert _ts_enabled(tmp_path / ".env") == "TAILSCALE_ENABLED=false"
    assert fake.acciones == [] and len(fake.preguntas) == 1


def test_init_env_installs_and_logs_in_with_permission_for_each_step(tmp_path, monkeypatch):
    fake = FakeTailscale(monkeypatch, estados=["no_instalado", "sin_sesion"],
                         ips=[None, None, "100.101.102.103"], respuestas=["s", "s", "s"])
    assert init_env.main(["--target", str(tmp_path / ".env")]) == 0
    assert fake.acciones == ["instalar", "sesion"]
    assert len(fake.preguntas) == 3                                     # usar Tailscale, instalar, sesión
    assert _ts_enabled(tmp_path / ".env") == "TAILSCALE_ENABLED=true"
    assert "100.101.102.103" not in (tmp_path / ".env").read_text(encoding="utf-8")


def test_init_env_declining_install_or_login_keeps_tailscale_off(tmp_path, monkeypatch):
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=[None], respuestas=["s", "n"])
    assert init_env.main(["--target", str(tmp_path / "a.env")]) == 0
    assert fake.acciones == [] and _ts_enabled(tmp_path / "a.env") == "TAILSCALE_ENABLED=false"

    fake = FakeTailscale(monkeypatch, estados=["sin_sesion"], ips=[None], respuestas=["s", "n"])
    assert init_env.main(["--target", str(tmp_path / "b.env")]) == 0
    assert fake.acciones == [] and _ts_enabled(tmp_path / "b.env") == "TAILSCALE_ENABLED=false"


def test_init_env_failed_install_or_pending_approval_keeps_tailscale_off(tmp_path, monkeypatch):
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=[None], respuestas=["s", "s"], instala=False)
    assert init_env.main(["--target", str(tmp_path / "a.env")]) == 0
    assert fake.acciones == ["instalar"] and _ts_enabled(tmp_path / "a.env") == "TAILSCALE_ENABLED=false"

    fake = FakeTailscale(monkeypatch, estados=["pendiente_aprobacion"], ips=[None], respuestas=["s"])
    assert init_env.main(["--target", str(tmp_path / "b.env")]) == 0
    assert fake.acciones == [] and _ts_enabled(tmp_path / "b.env") == "TAILSCALE_ENABLED=false"


def test_init_env_tailscale_flag(tmp_path, monkeypatch):
    # --tailscale no: ni pregunta ni consulta Tailscale.
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=["100.101.102.103"])
    assert init_env.main(["--target", str(tmp_path / "no.env"), "--tailscale", "no"]) == 0
    assert _ts_enabled(tmp_path / "no.env") == "TAILSCALE_ENABLED=false" and fake.acciones == []
    # --tailscale si sin terminal: lo activa sin instalar nada (VEXA avisará al arrancar).
    fake = FakeTailscale(monkeypatch, estados=["no_instalado"], ips=[None], tty=False)
    assert init_env.main(["--target", str(tmp_path / "si.env"), "--tailscale", "si"]) == 0
    assert _ts_enabled(tmp_path / "si.env") == "TAILSCALE_ENABLED=true" and fake.acciones == []
    # --tailscale si en una terminal: ofrece el inicio de sesión sin preguntar si se quiere usar.
    fake = FakeTailscale(monkeypatch, estados=["sin_sesion"], ips=[None, None, "100.101.102.103"], respuestas=["s"])
    assert init_env.main(["--target", str(tmp_path / "si2.env"), "--tailscale", "si"]) == 0
    assert _ts_enabled(tmp_path / "si2.env") == "TAILSCALE_ENABLED=true" and fake.acciones == ["sesion"]


@pytest.fixture
def server(monkeypatch, tmp_path):
    web = _web_app(monkeypatch, tmp_path)
    vault.key_bytes()                                               # asegura que exista vault.key
    monkeypatch.setattr(clave_recuperacion, "load_settings", lambda: web.settings)
    return web


def test_recovery_key_cli_refuses_cloud_folders(server, tmp_path):
    with pytest.raises(SystemExit):
        clave_recuperacion.main([str(tmp_path / "OneDrive" / "clave.vexakey")])


def test_recovery_key_cli_creates_a_file_that_opens_with_the_password(server, tmp_path, monkeypatch):
    answers = iter(["una contraseña larga", "una contraseña larga"])
    monkeypatch.setattr(clave_recuperacion.getpass, "getpass", lambda _prompt: next(answers))
    destination = tmp_path / "usb" / "vexa-clave.vexakey"
    destination.parent.mkdir()
    assert clave_recuperacion.main([str(destination)]) == 0
    assert recovery.load_recovery(destination, "una contraseña larga") == vault.key_bytes()


def test_recovery_key_cli_rejects_mismatched_passwords(server, tmp_path, monkeypatch):
    answers = iter(["una contraseña larga", "otra contraseña distinta"])
    monkeypatch.setattr(clave_recuperacion.getpass, "getpass", lambda _prompt: next(answers))
    with pytest.raises(SystemExit):
        clave_recuperacion.main([str(tmp_path / "clave.vexakey")])
    assert not (tmp_path / "clave.vexakey").exists()
