"""Avance de casos, panel de seguimiento, contraseñas propias y carga de documentos a casos existentes."""
import io
from pathlib import Path

import pytest

from helpers import CSRF, PASSWORD, _client_as, _web_app, add_case, add_document, add_user, admin_id
from vexa.security import vault
from vexa.services import users as user_service


@pytest.fixture
def firm(monkeypatch, tmp_path):
    web = _web_app(monkeypatch, tmp_path)
    ids = {"admin": admin_id(web), "lawyer": add_user(web, "luis"), "other": add_user(web, "otra")}
    ids["case"] = add_case(web, ids["admin"], user_id=ids["lawyer"], title="Arriendo")
    add_document(web, ids["case"], ids["admin"], "contrato.txt", b"Contrato.")
    return web, ids


def _token(client):
    with client.session_transaction() as s:
        return s["csrf_token"]


def _post(client, path, **data):
    return client.post(path, data={"csrf_token": CSRF, **data})


# ------------------------------------------------------------------ avance
def test_admin_updates_progress_and_note_is_encrypted(firm):
    web, ids = firm
    response = _post(_client_as(web, ids["admin"]), f"/case/{ids['case']}/progress", status="en_revision",
                     progress="70", note="Falta la firma del arrendador.")
    assert response.status_code == 302
    with web.connect_db() as db:
        case = db.execute("SELECT status, progress FROM cases WHERE id = ?", (ids["case"],)).fetchone()
        stored = db.execute("SELECT note, kind FROM case_updates").fetchone()
    assert tuple(case) == ("en_revision", 70)
    assert stored["note"].startswith(vault.TEXT_PREFIX) and "firma" not in stored["note"] and stored["kind"] == "avance"
    page = _client_as(web, ids["lawyer"]).get(f"/case/{ids['case']}").get_data(as_text=True)
    assert "Falta la firma del arrendador." in page and "En revisión" in page



def test_closed_case_disables_ai_chat_and_goes_last(firm):
    web, ids = firm
    admin = _client_as(web, ids["admin"])
    later = add_case(web, ids["admin"], user_id=ids["lawyer"], title="Herencia")
    with web.connect_db() as db:                     # el caso cerrado vence antes, pero igual va al final
        db.execute("UPDATE cases SET due_at = '2030-01-01T10:00' WHERE id = ?", (ids["case"],))
        db.execute("UPDATE cases SET due_at = '2031-01-01T10:00' WHERE id = ?", (later,))
    _post(admin, f"/case/{ids['case']}/progress", status="cerrado", progress="100", close_reason="completado")
    lawyer = _client_as(web, ids["lawyer"])
    page = lawyer.get(f"/case/{ids['case']}").get_data(as_text=True)
    assert 'data-closed="1"' in page and "el chat con la IA está desactivado" in page
    response = lawyer.post(f"/api/case/{ids['case']}/chat", json={"question": "¿Qué dice el contrato?"},
                           headers={"X-CSRF-Token": CSRF})
    assert response.status_code == 409 and response.get_json()["ok"] is False
    listing = lawyer.get("/lawyer").get_data(as_text=True)
    assert listing.index("Herencia") < listing.index("Arriendo")
    _post(admin, f"/case/{ids['case']}/progress", status="en_curso", progress="50")  # al reabrir vuelve el chat
    assert 'data-closed="1"' not in lawyer.get(f"/case/{ids['case']}").get_data(as_text=True)


def test_admin_deletes_case_with_confirmation_and_everything_goes(firm):
    web, ids = firm
    chief = add_user(web, "jefa", "chief_lawyer")                # sin abogados a cargo: el caso no es suyo
    with web.connect_db() as db:
        stored = Path(db.execute("SELECT stored_path FROM documents WHERE case_id = ?", (ids["case"],)).fetchone()[0])
    assert stored.is_file()
    path = f"/admin/cases/{ids['case']}/delete"
    _post(_client_as(web, chief), path, confirm="ELIMINAR")                              # fuera de su alcance
    assert _post(_client_as(web, ids["lawyer"]), path, confirm="ELIMINAR").status_code == 403
    admin = _client_as(web, ids["admin"])
    _post(admin, f"/case/{ids['case']}/notes", note="Nota.")
    _post(admin, path, confirm="no")                                                     # sin confirmar: no borra
    with web.connect_db() as db:
        assert db.execute("SELECT COUNT(*) FROM cases WHERE id = ?", (ids["case"],)).fetchone()[0] == 1
    assert _post(admin, path, confirm="eliminar").status_code == 302
    with web.connect_db() as db:
        for table in ("cases", "documents", "case_assignments", "case_updates"):
            column = "id" if table == "cases" else "case_id"
            assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (ids["case"],)).fetchone()[0] == 0
        results = [tuple(r) for r in db.execute("SELECT result, details FROM audit_log WHERE action = 'cases.delete'")]
    assert not stored.exists() and [r[0] for r in results] == ["denied", "denied", "denied", "ok"][-len(results):]
    assert results[-1] == ("ok", '{"documentos": 1}')
    assert _client_as(web, ids["lawyer"]).get(f"/case/{ids['case']}").status_code in (403, 404)
    text = admin.get("/admin/audit").get_data(as_text=True)
    assert f"Eliminó el caso #{ids['case']} con 1 documento(s)" in text

def test_lawyer_writes_notes_but_cannot_change_progress(firm):
    web, ids = firm
    lawyer = _client_as(web, ids["lawyer"])
    page = lawyer.get(f"/case/{ids['case']}").get_data(as_text=True)
    assert 'name="progress"' not in page and "Registrar nota" in page
    assert _post(lawyer, f"/case/{ids['case']}/progress", status="cerrado", progress="100").status_code == 403
    assert _post(lawyer, f"/case/{ids['case']}/notes", note="Se obtuvo el certificado de dominio.").status_code == 302
    assert _post(lawyer, f"/case/{ids['case']}/notes", note="   ").status_code == 302      # vacía: no se guarda
    assert _post(_client_as(web, ids["other"]), f"/case/{ids['case']}/notes", note="x").status_code == 403
    with web.connect_db() as db:
        case = db.execute("SELECT status, progress FROM cases WHERE id = ?", (ids["case"],)).fetchone()
        rows = db.execute("SELECT kind, note, status, progress FROM case_updates").fetchall()
    assert tuple(case) == ("en_curso", 0)
    assert len(rows) == 1 and rows[0]["kind"] == "nota" and tuple(rows[0])[2:] == ("en_curso", 0)
    assert rows[0]["note"].startswith(vault.TEXT_PREFIX)
    page = lawyer.get(f"/case/{ids['case']}").get_data(as_text=True)
    assert "Nota del abogado" in page and "certificado de dominio" in page


def _case_row(web):
    with web.connect_db() as db:
        return tuple(db.execute("SELECT status, progress, close_reason FROM cases").fetchone())


def test_closing_requires_a_reason_and_only_completed_means_100(firm):
    web, ids = firm
    client = _client_as(web, ids["admin"])
    path = f"/case/{ids['case']}/progress"
    _post(client, path, status="cerrado", progress="40")                         # sin motivo: rechazado
    _post(client, path, status="cerrado", progress="40", close_reason="inventado")
    _post(client, path, status="inventado", progress="10")
    _post(client, path, status="en_curso", progress="150")
    assert _case_row(web) == ("en_curso", 0, "")
    _post(client, path, status="cerrado", progress="40", close_reason="abandono")  # se conserva el 40 %
    assert _case_row(web) == ("cerrado", 40, "abandono")
    page = client.get(f"/case/{ids['case']}").get_data(as_text=True)
    assert "Cerrado · Abandono · 40 %" in page
    _post(client, path, status="en_curso", progress="45", close_reason="abandono")  # reabrir borra el motivo
    assert _case_row(web) == ("en_curso", 45, "")
    _post(client, path, status="cerrado", progress="70", close_reason="completado")  # completado = 100 %
    assert _case_row(web) == ("cerrado", 100, "completado")
    with web.connect_db() as db:
        rows = db.execute("SELECT status, progress, close_reason FROM case_updates ORDER BY id").fetchall()
        audit = db.execute("SELECT details FROM audit_log WHERE action = 'cases.progress_update' ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("cerrado", 40, "abandono"), ("en_curso", 45, ""), ("cerrado", 100, "completado")]
    assert '"motivo": "abandono"' in audit[0][0]


def test_closed_case_shows_reason_and_gray_deadline(firm):
    web, ids = firm
    admin = _client_as(web, ids["admin"])
    _post(admin, f"/case/{ids['case']}/progress", status="cerrado", progress="30", close_reason="desistimiento")
    follow = admin.get("/admin/seguimiento").get_data(as_text=True)
    assert "Cerrado · Desistimiento del cliente" in follow and 'class="deadline-cerrado"' in follow
    cards = _client_as(web, ids["lawyer"]).get("/lawyer").get_data(as_text=True)
    assert "Cerrado · Desistimiento del cliente" in cards and 'data-deadline="cerrado"' in cards
    text = admin.get("/admin/audit").get_data(as_text=True)
    assert "Cerrado (desistimiento del cliente), 30 %" in text


def test_unassigned_lawyer_cannot_update_progress(firm):
    web, ids = firm
    response = _post(_client_as(web, ids["other"]), f"/case/{ids['case']}/progress", status="cerrado", progress="100")
    assert response.status_code == 403
    with web.connect_db() as db:
        assert db.execute("SELECT status FROM cases").fetchone()[0] == "en_curso"


def test_follow_up_panel_is_for_case_managers_and_shows_progress(firm):
    web, ids = firm
    _post(_client_as(web, ids["admin"]), f"/case/{ids['case']}/progress", status="pendiente", progress="20",
          note="nota privada del expediente")
    assert _client_as(web, ids["lawyer"]).get("/admin/seguimiento").status_code == 403
    page = _client_as(web, ids["admin"]).get("/admin/seguimiento")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "Arriendo" in text and "Pendiente" in text and 'value="20"' in text
    assert "nota privada" not in text                 # el panel muestra metadatos, no notas


def test_follow_up_traffic_light_marks_overdue_soon_and_on_time(firm):
    from datetime import datetime, timedelta
    web, ids = firm
    soon = add_case(web, ids["admin"], user_id=ids["lawyer"], title="Pronto")
    late = add_case(web, ids["admin"], user_id=ids["lawyer"], title="Atrasado")
    closed = add_case(web, ids["admin"], user_id=ids["lawyer"], title="Cerrado viejo")
    fmt = "%Y-%m-%dT%H:%M"
    with web.connect_db() as db:
        db.execute("UPDATE cases SET due_at = ? WHERE id = ?", ((datetime.now() + timedelta(days=2)).strftime(fmt), soon))
        db.execute("UPDATE cases SET due_at = ? WHERE id IN (?, ?)", ((datetime.now() - timedelta(days=1)).strftime(fmt), late, closed))
        db.execute("UPDATE cases SET status = 'cerrado' WHERE id = ?", (closed,))
    data = __import__("vexa.services.cases", fromlist=["follow_up"]).follow_up(web.settings.db_path)
    state = {c["title"]: c["deadline_state"] for c in data["cases"]}
    assert state == {"Arriendo": "al_dia", "Pronto": "pronto", "Atrasado": "vencido", "Cerrado viejo": "cerrado"}
    text = _client_as(web, ids["admin"]).get("/admin/seguimiento").get_data(as_text=True)
    assert 'class="deadline-vencido"' in text and 'class="deadline-pronto"' in text and 'class="deadline-al_dia"' in text


def test_admin_changes_due_date_and_it_is_audited(firm):
    web, ids = firm
    path = f"/admin/cases/{ids['case']}/due"
    assert _post(_client_as(web, ids["lawyer"]), path, due_at="2099-06-01T10:00").status_code == 403
    admin = _client_as(web, ids["admin"])
    assert 'name="due_at"' in admin.get("/admin/seguimiento").get_data(as_text=True)
    assert _post(admin, path, due_at="2000-01-01T10:00").status_code == 302     # pasada: se rechaza
    assert _post(admin, path, due_at="no-es-fecha").status_code == 302
    with web.connect_db() as db:
        assert db.execute("SELECT due_at FROM cases WHERE id = ?", (ids["case"],)).fetchone()[0] == "2099-01-01T00:00"
    response = _post(admin, path, due_at="2099-06-01T10:00")
    assert response.status_code == 302 and response.headers["Location"].endswith("/admin/seguimiento")
    with web.connect_db() as db:
        assert db.execute("SELECT due_at FROM cases WHERE id = ?", (ids["case"],)).fetchone()[0] == "2099-06-01T10:00"
        rows = db.execute("SELECT result FROM audit_log WHERE action = 'cases.due_date_change'").fetchall()
    assert [r[0] for r in rows].count("ok") == 1 and [r[0] for r in rows].count("denied") == 2


def test_chief_changes_due_date_and_deletes_only_cases_in_scope(firm):
    from helpers import supervise
    web, ids = firm
    chief = add_user(web, "jefa", role="chief_lawyer")
    supervise(web, chief, ids["lawyer"])                        # Arriendo es de su abogado; el otro caso no
    outside = add_case(web, ids["admin"], user_id=ids["other"], title="Ajeno")
    client = _client_as(web, chief)
    page = client.get("/admin/seguimiento").get_data(as_text=True)
    assert 'name="due_at"' in page and 'name="confirm"' in page and "Ajeno" not in page
    _post(client, f"/admin/cases/{outside}/due", due_at="2099-06-01T10:00")
    _post(client, f"/admin/cases/{outside}/delete", confirm="ELIMINAR")
    _post(client, f"/admin/cases/{ids['case']}/due", due_at="2099-07-01T10:00")
    with web.connect_db() as db:
        assert db.execute("SELECT due_at FROM cases WHERE id = ?", (outside,)).fetchone()[0] == "2099-01-01T00:00"
        assert db.execute("SELECT due_at FROM cases WHERE id = ?", (ids["case"],)).fetchone()[0] == "2099-07-01T10:00"
    _post(client, f"/admin/cases/{ids['case']}/delete", confirm="ELIMINAR")
    with web.connect_db() as db:
        assert [r[0] for r in db.execute("SELECT id FROM cases")] == [outside]
        results = sorted((r[0], r[1]) for r in db.execute(
            "SELECT action, result FROM audit_log WHERE action IN ('cases.due_date_change', 'cases.delete')"))
    assert results == [("cases.delete", "denied"), ("cases.delete", "ok"),
                       ("cases.due_date_change", "denied"), ("cases.due_date_change", "ok")]


# --------------------------------------------------------------- contraseñas
def test_new_accounts_must_change_their_temporary_password(firm):
    web, ids = firm
    admin = _client_as(web, ids["admin"])
    _post(admin, "/admin/users", name="Nueva", username="nueva", password="Temporal12345", role="lawyer")
    client = web.app.test_client()
    with client.session_transaction() as s:
        s["csrf_token"] = CSRF
    client.post("/login", data={"username": "nueva", "password": "Temporal12345", "csrf_token": CSRF})
    assert client.get("/lawyer").headers["Location"].endswith("/account/password")
    assert client.get("/api/ollama/status").status_code == 403
    response = client.post("/account/password", data={"csrf_token": _token(client), "current_password": "Temporal12345",
                                                      "new_password": "MiClaveNueva123", "confirm_password": "MiClaveNueva123"})
    assert response.status_code == 302
    with client.session_transaction() as s:
        token = s["csrf_token"]
    assert token != CSRF
    assert client.get("/lawyer").status_code == 200


def test_password_change_requires_current_password_and_logs_out_other_sessions(firm):
    web, ids = firm
    first = web.app.test_client()
    second = web.app.test_client()
    for c in (first, second):
        with c.session_transaction() as s:
            s["csrf_token"] = CSRF
        c.post("/login", data={"username": "luis", "password": PASSWORD, "csrf_token": CSRF})
        assert c.get("/lawyer").status_code == 200
    bad = first.post("/account/password", data={"csrf_token": _token(first), "current_password": "incorrecta",
                                                 "new_password": "OtraClave12345", "confirm_password": "OtraClave12345"})
    assert b"no es correcta" in bad.data
    with first.session_transaction() as s:
        token = s["csrf_token"]
    first.post("/account/password", data={"csrf_token": token, "current_password": PASSWORD,
                                          "new_password": "OtraClave12345", "confirm_password": "OtraClave12345"})
    assert first.get("/lawyer").status_code == 200          # la sesión que cambió la clave sigue
    assert second.get("/lawyer").status_code == 302          # la otra sesión se cerró
    with web.connect_db() as db:
        rows = db.execute("SELECT details FROM audit_log WHERE action = 'auth.password_change'").fetchall()
    assert rows and all("OtraClave" not in (r[0] or "") for r in rows)


def test_admin_reset_password_forces_change_and_chief_cannot_reset_admin(firm):
    web, ids = firm
    _post(_client_as(web, ids["admin"]), f"/admin/users/{ids['lawyer']}/password", password="Temporal99999")
    with web.connect_db() as db:
        assert db.execute("SELECT must_change_password FROM users WHERE id = ?", (ids["lawyer"],)).fetchone()[0] == 1
    assert _client_as(web, ids["lawyer"]).get("/lawyer").status_code == 302     # sesión anterior invalidada
    chief = add_user(web, "jefa", "chief_lawyer")
    _post(_client_as(web, chief), f"/admin/users/{ids['admin']}/password", password="Hackeo123456")
    with web.connect_db() as db:
        assert db.execute("SELECT must_change_password FROM users WHERE id = ?", (ids["admin"],)).fetchone()[0] == 0


def test_admin_edits_name_and_username_and_login_uses_new_username(firm):
    web, ids = firm
    admin = _client_as(web, ids["admin"])
    _post(admin, f"/admin/users/{ids['lawyer']}/account", name="  Luis   Pérez ", username="lperez")
    with web.connect_db() as db:
        row = db.execute("SELECT name, username FROM users WHERE id = ?", (ids["lawyer"],)).fetchone()
        audit_row = db.execute("SELECT details FROM audit_log WHERE action = 'users.account_update' "
                               "AND result = 'ok'").fetchone()
    assert (row["name"], row["username"]) == ("Luis Pérez", "lperez")
    assert audit_row is not None and "usuario" in audit_row[0]
    assert user_service.authenticate(web.db_path, "lperez", PASSWORD)
    assert not user_service.authenticate(web.db_path, "luis", PASSWORD)


def test_account_update_rejects_duplicates_spaces_and_unmanaged_accounts(firm):
    web, ids = firm
    admin = _client_as(web, ids["admin"])
    _post(admin, f"/admin/users/{ids['lawyer']}/account", name="Luis", username="otra")      # ya existe
    _post(admin, f"/admin/users/{ids['lawyer']}/account", name="Luis", username="luis p")    # con espacio
    with web.connect_db() as db:
        assert db.execute("SELECT username FROM users WHERE id = ?", (ids["lawyer"],)).fetchone()[0] == "luis"
    chief = add_user(web, "jefa", "chief_lawyer")
    _post(_client_as(web, chief), f"/admin/users/{ids['admin']}/account", name="X", username="hackeado")
    _post(_client_as(web, chief), f"/admin/users/{ids['lawyer']}/account", name="X", username="hackeado")
    with web.connect_db() as db:
        assert db.execute("SELECT COUNT(*) FROM users WHERE username = 'hackeado'").fetchone()[0] == 0
        denied = db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'users.account_update' "
                            "AND result = 'denied'").fetchone()[0]
    assert denied == 4


def test_initial_admin_with_generated_password_must_change_it(monkeypatch, tmp_path):
    web = _web_app(monkeypatch, tmp_path)
    uid = admin_id(web, pending_password_change=True)
    with web.connect_db() as db:
        assert db.execute("SELECT must_change_password FROM users WHERE id = ?", (uid,)).fetchone()[0] == 1


# ----------------------------------------------------------- carga de documentos
def test_admin_uploads_documents_to_existing_case_encrypted(firm):
    web, ids = firm
    response = _client_as(web, ids["admin"]).post(
        f"/case/{ids['case']}/documents", content_type="multipart/form-data",
        data={"csrf_token": CSRF, "documents": (io.BytesIO(b"Anexo confidencial"), "anexo.txt")})
    assert response.status_code == 302
    with web.connect_db() as db:
        row = db.execute("SELECT stored_path, restricted FROM documents WHERE original_name = 'anexo.txt'").fetchone()
    assert row is not None and row["restricted"] == 0
    raw = Path(row["stored_path"]).read_bytes()
    assert raw.startswith(vault.MAGIC) and b"confidencial" not in raw


def test_lawyer_cannot_upload_and_bad_formats_are_rejected(firm):
    web, ids = firm
    response = _client_as(web, ids["lawyer"]).post(
        f"/case/{ids['case']}/documents", content_type="multipart/form-data",
        data={"csrf_token": CSRF, "documents": (io.BytesIO(b"x"), "anexo.txt")})
    assert response.status_code == 403
    _client_as(web, ids["admin"]).post(
        f"/case/{ids['case']}/documents", content_type="multipart/form-data",
        data={"csrf_token": CSRF, "documents": (io.BytesIO(b"MZ"), "virus.exe")})
    with web.connect_db() as db:
        assert db.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_uploaded_restricted_document_is_hidden_from_assigned_lawyer(firm):
    web, ids = firm
    _client_as(web, ids["admin"]).post(
        f"/case/{ids['case']}/documents", content_type="multipart/form-data",
        data={"csrf_token": CSRF, "restricted": "1", "documents": (io.BytesIO(b"Reservado"), "reservado.txt")})
    page = _client_as(web, ids["lawyer"]).get(f"/case/{ids['case']}").get_data(as_text=True)
    assert "reservado.txt" not in page and "contrato.txt" in page
