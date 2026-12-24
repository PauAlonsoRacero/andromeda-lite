"""PMN-019…030 (agente F1): lógica pura de integración nativa. SIMULADO: nada se probó en macOS/Windows reales ni con pywebview."""
import os
import re
import stat
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.desktop import bridge, deeplink, datastore, lifecycle, notify, pathsafe, permissions, webview_runtime  # noqa: E402

PORT = 8123
URL = f"http://127.0.0.1:{PORT}/"


# ── S-04 / PMN-029: permisos 0o700 ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name != "posix", reason="chmod real solo en POSIX")
def test_ensure_data_dir_is_0700_even_with_umask_022(tmp_path, monkeypatch):
    from app.core import paths
    old = os.umask(0o022)
    try:
        d = tmp_path / "nuevo"
        monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
        assert stat.S_IMODE(paths.ensure_data_dir().stat().st_mode) == 0o700
        e = tmp_path / "existente"
        e.mkdir()
        os.chmod(e, 0o755)
        monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(e))
        paths.ensure_data_dir()
        assert stat.S_IMODE(e.stat().st_mode) == 0o700
    finally:
        os.umask(old)


@pytest.mark.skipif(os.name != "posix", reason="POSIX")
def test_harden_skips_symlink_and_sticky(tmp_path):
    from app.core import paths
    real = tmp_path / "real"
    real.mkdir()
    os.chmod(real, 0o755)
    link = tmp_path / "link"
    link.symlink_to(real)
    assert paths.harden_dir(link) == "skipped:symlink"
    assert stat.S_IMODE(real.stat().st_mode) == 0o755          # el destino no se toca
    sticky = tmp_path / "sticky"
    sticky.mkdir()
    os.chmod(sticky, 0o1777)
    assert paths.harden_dir(sticky) == "skipped:sticky"


@pytest.mark.skipif(os.name != "posix", reason="POSIX")
def test_private_tmp_and_cleanup_stays_inside(tmp_path):
    t = datastore.private_tmp_dir(tmp_path)
    assert stat.S_IMODE(t.stat().st_mode) == 0o700
    outside = tmp_path / "fuera.txt"
    outside.write_text("no tocar")
    (t / "viejo.txt").write_text("x")
    (t / "enlace").symlink_to(outside)
    (t / "reciente.txt").write_text("y")
    now = time.time()
    os.utime(t / "viejo.txt", (now - 9e5, now - 9e5))
    os.utime(t / "enlace", (now - 9e5, now - 9e5), follow_symlinks=False)
    assert datastore.cleanup_stale_tmp(t, max_age_s=86400, now=now) == 2
    assert outside.exists() and (t / "reciente.txt").exists()


def test_secret_notice_and_argv_redaction():
    n = datastore.secret_notice({"mode": "file", "backend": "archivo"}, "win32")
    assert n["plaintext_fallback"] and n["level"] == "warn" and n["windows_acl_not_applied"]
    assert not datastore.secret_notice({"mode": "keyring"}, "darwin")["plaintext_fallback"]
    assert datastore.secret_notice({"mode": "mixed"}, "linux")["plaintext_fallback"]
    out = datastore.redact_argv(["app", "--token", "CANARIO123456", "--api-key=sk-abcdefgh12345", "x Bearer abcdefghijkl"])
    assert not datastore.contains_canary(" ".join(out), ["CANARIO123456", "sk-abcdefgh12345", "abcdefghijkl"])


def test_credentials_metadata_has_no_secret(tmp_path):
    from app.core import credentials
    b = credentials.Broker(tmp_path / "accounts.json", getter=lambda k: "CANARIO-SECRETO-999")
    a = b.connect("github", "mi cuenta", "gh_key")
    class D: kind = "allow"
    assert b.resolve(a.ref, decision=D()) == "CANARIO-SECRETO-999"
    assert "CANARIO-SECRETO-999" not in (tmp_path / "accounts.json").read_text()
    assert "CANARIO-SECRETO-999" not in credentials.scrub("x CANARIO-SECRETO-999")


# ── PMN-019: puente y menú ───────────────────────────────────────────────────────────────────────────────────────
def _inv(cid, args=None, win="main", url=URL):
    return bridge.validate_invocation(cid, args, window_kind=win, current_url=url, port=PORT)


def test_bridge_accepts_only_listed_ids_from_trusted_window():
    assert isinstance(_inv("app.palette.toggle"), bridge.Invocation)
    assert _inv("app.palette.toggle", win="artifact") == bridge.Rejection("untrusted-window")
    assert _inv("app.palette.toggle", win=None).reason == "untrusted-window"
    for bad in ("http://evil.example/", "about:blank", "file:///etc/passwd", "data:text/html,x", f"http://127.0.0.1:{PORT+1}/",
                f"http://user@127.0.0.1:{PORT}/", None, ""):
        assert _inv("app.palette.toggle", url=bad).reason == "untrusted-origin", bad
    assert _inv("os.system").reason == "unknown-command"
    assert _inv(None).reason == "forbidden-command"


def test_bridge_never_approves_or_executes():
    for bad in ("agent.approve", "tool.approve_all", "perm.grant", "app.exec", "js.eval", "shell.run", "x.allow"):
        assert isinstance(_inv(bad), bridge.Rejection)
    assert not [c for c in bridge.COMMANDS if any(f in c for f in bridge._FORBIDDEN_FRAGMENTS)]


def test_bridge_typed_args():
    assert _inv("window.close", {"x": 1}).reason == "unexpected-args"
    assert _inv("window.close", "rm -rf").reason == "bad-args"
    bridge.COMMANDS["t.cmd"] = {"kind": "native", "args": {"n": {"type": "int", "min": 0, "max": 5}, "m": {"type": "enum", "values": ["a"]}}}
    try:
        assert _inv("t.cmd", {"n": 3, "m": "a"}).args == {"n": 3, "m": "a"}
        assert _inv("t.cmd", {"n": True}).reason == "bad-arg-type"      # bool no es int
        assert _inv("t.cmd", {"n": 9}).reason == "bad-arg-type"
        assert _inv("t.cmd", {"m": "b"}).reason == "bad-arg-type"
    finally:
        del bridge.COMMANDS["t.cmd"]


def test_web_command_ids_exist_in_js_registry_and_menu_uses_them():
    js = (ROOT / "frontend/src/services/commands.js").read_text(encoding="utf-8")
    registry_ids = set(re.findall(r"\{ id: '([a-z0-9_.\-]+)'", js))
    web = {c for c, v in bridge.COMMANDS.items() if v["kind"] == "web"}
    assert web <= registry_ids, web - registry_ids
    for plat in ("darwin", "win32", "linux"):
        ids = bridge.menu_command_ids(bridge.menu_spec(plat))
        assert ids <= set(bridge.COMMANDS)
        assert ids & web
    # i18n del menú presentes en los 6 idiomas
    keys = {i["titleKey"] for m in bridge.menu_spec("darwin") for i in m["items"] if i} | {m["titleKey"] for m in bridge.menu_spec("win32")}
    for lang in ("es", "en", "ca", "de", "fr", "zh"):
        txt = (ROOT / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        assert [k for k in keys if f"'{k}'" not in txt] == [], lang


def test_to_pywebview_menu_feature_detection_and_dispatch():
    class M:
        class Menu:
            def __init__(s, t, i): s.title, s.items = t, i
        class MenuAction:
            def __init__(s, t, f): s.title, s.function = t, f
        class MenuSeparator: pass
    seen = []
    menu = bridge.to_pywebview_menu(bridge.menu_spec("darwin"), seen.append, lambda k: k, M)
    actions = [i for m in menu for i in m.items if isinstance(i, M.MenuAction)]
    for a in actions:
        a.function()
    assert seen == [i["id"] for m in bridge.menu_spec("darwin") for i in m["items"] if i]    # una ejecución por elemento
    assert bridge.to_pywebview_menu(bridge.menu_spec("darwin"), seen.append, str, object()) == []
    assert bridge.to_pywebview_menu(bridge.menu_spec("darwin"), seen.append, str, None) == []


def test_label_resolver_reads_source_i18n_and_falls_back():
    tr = bridge.label_resolver("es", [ROOT / "frontend/src/i18n"])
    assert tr("pmn.menu_file") == "Archivo" and tr("pal.sc_settings") == "Abrir ajustes"
    assert bridge.label_resolver("es", [])("pmn.menu_file") == "File"


# ── PMN-020 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_close_policy():
    d = lifecycle.decide("window_close", platform="darwin")
    assert d.action == "quit"
    for ev in ("window_close", "quit"):
        d = lifecycle.decide(ev, platform="win32", active_jobs=2)
        assert d.action == "prompt" and set(d.choices) == set(lifecycle.CHOICES) and not d.approvals_changed
    d = lifecycle.decide("quit", platform="darwin", approvals_pending=1)
    assert d.action == "prompt" and d.approvals_pending == 1 and d.approvals_changed is False
    # bandeja: solo cerrar ventana, opt-in Y disponible; salir explícito siempre pregunta
    assert lifecycle.decide("window_close", platform="win32", active_jobs=1, tray_enabled=True, tray_available=True).action == "hide_to_tray"
    assert lifecycle.decide("window_close", platform="win32", active_jobs=1, tray_enabled=True, tray_available=False).action == "prompt"
    assert lifecycle.decide("quit", platform="win32", active_jobs=1, tray_enabled=True, tray_available=True).action == "prompt"
    assert lifecycle.decide("desconocido", platform="win32", active_jobs=1).action == "keep_open"
    assert lifecycle.tray_supported("win32") is False


def test_close_choices_and_own_processes_only():
    assert lifecycle.apply_choice("keep_open").steps == ()
    assert lifecycle.apply_choice("checkpoint_and_quit").job_state == "interrupted"
    assert lifecycle.apply_choice("cancel_and_quit").steps[-1] == "exit"
    assert lifecycle.apply_choice("approve_all").steps == ()
    assert lifecycle.select_stoppable([10, 20, 30], {20}) == [20]       # Ollama preexistente (10, 30) intacto


# ── PMN-021 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_permission_matrix_states_and_no_prompt_loop():
    m = permissions.matrix("darwin", {"microphone": "Denied", "notifications": "NotDetermined"})
    assert m["microphone"] == "denied" and m["notifications"] == "not_requested" and m["files"] == "granted"
    assert m["screen_recording"] == m["accessibility"] == m["full_disk_access"] == "unsupported"
    assert permissions.matrix("linux")["microphone"] == "unsupported"
    assert permissions.from_os_status("microphone", "win32", "restricted") == "restricted"
    assert set(m.values()) <= set(permissions.STATES)
    ok = dict(user_gesture=True, prompted_this_session=False)
    assert permissions.may_prompt("microphone", "darwin", "not_requested", **ok)
    assert not permissions.may_prompt("microphone", "darwin", "not_requested", user_gesture=False, prompted_this_session=False)
    assert not permissions.may_prompt("microphone", "darwin", "not_requested", user_gesture=True, prompted_this_session=True)
    assert not permissions.may_prompt("microphone", "darwin", "denied", **ok)
    assert not permissions.may_prompt("full_disk_access", "darwin", "not_requested", **ok)
    g = permissions.guidance("microphone", "win32", "denied")
    assert g["requires_admin"] is False and g["can_chat_without"] and g["settings_hint_key"] and g["fallback_key"]


# ── PMN-022 / 023 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_pathsafe_lexical_rejections():
    for raw, plat, why in [("", "linux", "empty"), ("/a/b\x00c", "linux", "control-chars"), ("/a/../b", "linux", "dotdot"),
                           ("//srv/share/x", "linux", "unc-or-device"), ("\\\\srv\\share\\x", "win32", "unc-or-device"),
                           ("\\\\?\\C:\\x", "win32", "unc-or-device"), ("C:\\a\\CON", "win32", "reserved-name"),
                           ("C:\\a\\f.txt:ads", "win32", "alternate-stream"), ("C:\\a\\f. ", "win32", "trailing-dot-space"),
                           ("/" + "a" * 5000, "linux", "too-long")]:
        assert pathsafe.lexical_check(raw, plat).reason == why, raw


def test_pathsafe_roots_symlink_unicode_case(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    ñ = root / "año café"                     # NFC en disco
    ñ.mkdir()
    f = ñ / "x.txt"
    f.write_text("1")
    assert pathsafe.check_path(str(f), platform="linux", roots=[str(root)]).ok
    # la misma ruta escrita en NFD (macOS) sigue dentro de la raíz
    import unicodedata
    nfd = unicodedata.normalize("NFD", str(f))
    assert pathsafe.is_within(nfd, str(root), "darwin")
    assert pathsafe.is_within(str(f).upper(), str(root), "darwin") and not pathsafe.is_within(str(f).upper(), str(root), "linux")
    outside = tmp_path / "secreto"
    outside.mkdir()
    (root / "enlace").symlink_to(outside)
    v = pathsafe.check_path(str(root / "enlace" / "a.txt"), platform="linux", roots=[str(root)])
    assert not v.ok and v.reason in ("symlink-escape", "outside-roots")
    assert pathsafe.check_path("relativa/x", platform="linux", roots=[str(root)]).reason == "not-absolute"
    assert pathsafe.check_path(str(f), platform="linux", roots=[]).reason == "no-roots"
    assert not pathsafe.check_path(str(tmp_path / "otra" / "x"), platform="linux", roots=[str(root)]).ok
    # Windows (simulado, sin realpath real)
    ident = lambda p: p
    assert pathsafe.check_path("C:\\Users\\a\\p\\f.txt", platform="win32", roots=["C:\\Users\\a\\p"], realpath=ident).ok
    assert not pathsafe.check_path("C:\\Users\\a\\p2\\f.txt", platform="win32", roots=["C:\\Users\\a\\p"], realpath=ident).ok


def test_drop_sensitive_cloud_and_reveal():
    assert pathsafe.classify_drop("/home/u/.ssh/id_rsa", platform="linux").reason == "sensitive"
    assert pathsafe.classify_drop("C:\\Users\\u\\AppData\\Roaming\\Microsoft\\Credentials\\x", platform="win32").reason == "sensitive"
    assert pathsafe.classify_drop("/home/u/doc.txt", platform="linux").ok
    assert pathsafe.cloud_placeholder("/Users/u/iCloud/.informe.pdf.icloud", "darwin")
    assert pathsafe.cloud_placeholder("C:\\x", "win32", win_attrs=pathsafe.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
    assert not pathsafe.cloud_placeholder("C:\\x", "win32", win_attrs=0x20)
    v = pathsafe.Verdict(True, "", "/Users/u/p/a.txt")
    assert pathsafe.reveal_argv(v, "darwin") == ["open", "-R", "/Users/u/p/a.txt"]
    assert pathsafe.reveal_argv(pathsafe.Verdict(False, "dotdot"), "darwin") is None
    assert pathsafe.reveal_argv(v, "darwin", exists=False) is None


# ── PMN-024 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_notifications_generic_and_never_approve():
    ev = {"kind": "approval_needed", "run_id": "run_1", "project_id": "Secreto-Proyecto", "prompt": "mi clave sk-123", "path": "/home/u/x"}
    p = notify.plan(ev, permission="granted", supported=True)
    blob = repr(p)
    assert p and p.actions == () and p.open_target == {"route": "run", "run_id": "run_1"}
    assert "Secreto" not in blob and "sk-123" not in blob and "/home" not in blob
    base = dict(permission="granted", supported=True)
    assert notify.plan(ev, permission="denied", supported=True) is None
    assert notify.plan(ev, permission="not_requested", supported=True) is None
    assert notify.plan(ev, permission="granted", supported=False) is None
    assert notify.plan(ev, dnd=True, **base) is None and notify.plan(ev, incognito=True, **base) is None
    assert notify.plan(ev, viewing_run_id="run_1", **base) is None
    assert notify.plan({**ev, "kind": "token"}, **base) is None and notify.plan({**ev, "run_id": "../x"}, **base) is None
    assert notify.plan({"kind": "done_long", "run_id": "r", "duration_s": 5}, **base) is None
    assert notify.plan({"kind": "done_long", "run_id": "r", "duration_s": 500}, **base)
    t = [0.0]
    th = notify.Throttle(clock=lambda: t[0])
    assert notify.plan(ev, throttle=th, **base) and notify.plan(ev, throttle=th, **base) is None
    t[0] = 100
    assert notify.plan(ev, throttle=th, **base)
    assert notify.toast_supported("win32") is False and notify.toast_supported("win32", True)


def test_notification_click_never_executes():
    assert notify.resolve_click({"route": "run", "run_id": "r1"}, lambda i: True) == {"result": "open_run", "run_id": "r1"}
    assert notify.resolve_click({"route": "run", "run_id": "r1"}, lambda i: False) == {"result": "unavailable"}
    assert notify.resolve_click({"route": "approve", "run_id": "r1"}, lambda i: True) == {"result": "ignored"}


# ── PMN-026 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_pywebview_pin_matches_lock_and_runtime_checks(tmp_path):
    for plat in ("linux", "windows", "macos"):
        lock = (ROOT / "backend/locks" / f"desktop-{plat}.txt").read_text(encoding="utf-8")
        assert webview_runtime.pinned_pywebview(lock) == "6.2.1", plat
    assert webview_runtime.check_runtime("win32").status == "missing"
    assert webview_runtime.check_runtime("win32").action_key == "pmn.rt_install_webview2"
    assert webview_runtime.check_runtime("win32", webview2_version="120.0.2210.91").status == "unverified-min"   # mínimo sin medir
    assert webview_runtime.check_runtime("win32", webview2_version="100.0.1.1", min_webview2=(110, 0)).status == "outdated"
    assert webview_runtime.check_runtime("win32", webview2_version="basura").status == "unknown"
    assert webview_runtime.check_runtime("darwin").status == "unknown"
    assert webview_runtime.check_runtime("linux").status == "unsupported"
    data = str(tmp_path)
    assert webview_runtime.profile_dir(data) == os.path.join(data, "webview")       # no migra la carpeta existente
    assert webview_runtime.validate_profile_location(os.path.join(data, "webview"), data)[0]
    assert not webview_runtime.validate_profile_location("/Applications/Andromeda.app/Contents/x", data)[0]
    assert not webview_runtime.validate_profile_location("C:\\Program Files\\A\\webview", "C:\\Users\\u\\AppData", platform="win32")[0]


# ── PMN-030 ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_deeplink_strict():
    t = deeplink.parse_deeplink("andromeda://open/run/abc_123")
    assert t and t.kind == "run" and t.requires_confirmation and t.grants_approval is False
    for bad in ("andromeda://open/run/abc?approve=1", "andromeda://open/run/abc#x", "andromeda://open/run/a/b", "andromeda://evil/run/a",
                "andromeda://open/approve/a", "andromeda://open/run/../x", "http://open/run/a", "andromeda://u:p@open/run/a",
                "andromeda://open:80/run/a", "andromeda://open/run/a b", "andromeda://open/run/" + "x" * 65, "andromeda://open//run/a",
                "andromeda:open/run/a", "", None, "andromeda://open/run/a" + "\n"):
        assert deeplink.parse_deeplink(bad) is None, bad


def test_second_instance_args(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    f = root / "a.txt"
    f.write_text("x")
    acts, rej = deeplink.validate_second_instance_args(
        [str(f), "andromeda://open/chat/c1", "--doc-worker", "andromeda://open/run/a?approve=1", str(tmp_path / "otro.txt")],
        platform="linux", roots=[str(root)])
    assert acts == [{"action": "preview_file", "path": str(f.resolve()), "confirm": True},
                    {"action": "open_deeplink", "kind": "chat", "id": "c1", "confirm": True}]
    assert rej == ["option-not-allowed", "bad-deeplink", "too-many-args"] or "option-not-allowed" in rej and "bad-deeplink" in rej
    assert all("approve" not in a["action"] for a in acts)
    assert deeplink.validate_second_instance_args(["x"] * 10, platform="linux", roots=[])[1][0] == "too-many-args"


def test_global_hotkey_policy():
    ok = lambda b, p="darwin", **k: deeplink.validate_global_hotkey(b, p, enabled_opt_in=k.pop("opt", True), **k)
    assert ok("ctrl+shift+space")[0]
    assert ok("ctrl+shift+space", opt=False) == (False, "not-opted-in")
    assert ok("space") == (False, "needs-modifier-and-key") and ok("ctrl+shift") == (False, "needs-modifier-and-key")
    assert ok("cmd+space") == (False, "os-reserved") and ok("space+cmd") [0] is False
    assert ok("alt+tab", "win32") == (False, "os-reserved") and ok("win+l", "win32") == (False, "os-reserved")
    assert ok("ctrl+shift+space", taken=["Shift+Ctrl+Space"]) == (False, "conflict")


def test_menu_and_bridge_wired_in_desktop_py():
    src = (ROOT / "desktop.py").read_text(encoding="utf-8")
    assert "def invoke_command" in src and "validate_invocation" in src and "menu=native_menu(api)" in src
    assert "ANDROMEDA_NATIVE_MENU" in src                                     # opt-in hasta probarlo en SO real
    tb = (ROOT / "frontend/src/components/TitleBar.jsx").read_text(encoding="utf-8")
    assert "andromeda-command" in tb and "commandRegistry.execute(id" in tb
