"""core/config_precedence.py — CC-31: precedencia de configuración VISIBLE.

Responde a «¿qué valor rige y por qué?» para cada clave de seguridad y enseña la matriz clave × ámbito. Se apoya en el motor que ya
existe (`security_settings.resolve`, P48: managed > usuario > proyecto; el proyecto solo endurece) y le suma lo que ese motor no mira:
los archivos de seguridad que un repositorio NO puede aportar (ganchos, trust, políticas del usuario, máscaras de credenciales, perfiles de
aislamiento, secretos…). Una clave sensible hallada en la carpeta del repositorio se IGNORA y se AVISA: nunca se carga.

Ámbitos en Lite: `managed` (administrador, opcional) · `usuario` (carpeta de datos) · `proyecto` (repositorio). No existe un ámbito «local»
no versionado: se dice, no se simula. Solo lectura: no modifica ningún ajuste.
"""
from __future__ import annotations

from pathlib import Path

from app.platform_support import security_settings as ss

SCOPES = ("managed", "usuario", "proyecto")
# proyecto: "sí" (se une/aporta) · "solo endurece" (puede ir hacia lo más seguro) · "no" (se ignora y se avisa)
_BOOL_KEYS = tuple(ss._BOOLS_ESTRICTOS)
_MODE_KEYS = ("permissions.mode", "sandbox.network.mode")

# Archivos de seguridad que SOLO existen en la carpeta de datos del usuario: nunca se leen del repositorio.
USER_ONLY_FILES = ("hooks.json", "trust.json", "policies.json", "credential_masks.json", "isolation_profiles.json", "egress_credentials.json",
                   "egress_owners.json", "permissions.json", "mcp_secrets.json", "secrets.json", "accounts.json", "mcp_state.json",
                   "mcp_imported.json", "mcp_tool_classes.json", "runtime.json", "share_key.pem")


def matrix() -> list[dict]:
    """Matriz clave × ámbito (qué ámbito puede fijar cada clave y con qué límite)."""
    rows = []
    for k in _BOOL_KEYS:
        rows.append({"key": k, "managed": "fija y bloquea", "usuario": "fija", "proyecto": "solo endurece", "sensitive": True})
    for k in _MODE_KEYS:
        rows.append({"key": k, "managed": "fija y bloquea", "usuario": "fija", "proyecto": "solo endurece", "sensitive": True})
    for k in ss._LISTAS_RESTRICTIVAS:
        rows.append({"key": k, "managed": "suma", "usuario": "suma", "proyecto": "suma (un deny gana siempre)", "sensitive": False})
    for k in ss._LISTAS_AMPLIADORAS:
        rows.append({"key": k, "managed": "suma", "usuario": "suma", "proyecto": "no: se ignora y se avisa", "sensitive": True})
    rows.append({"key": "credentials.*(mask)", "managed": "suma", "usuario": "suma", "proyecto": "no: se ignora y se avisa", "sensitive": True})
    rows.append({"key": "credentials.*(deny)", "managed": "suma", "usuario": "suma", "proyecto": "suma", "sensitive": False})
    rows.append({"key": "policy.yaml (tools/default/rules)", "managed": "—", "usuario": "fija", "proyecto": "solo endurece (deny > ask)",
                 "sensitive": True})
    for f in USER_ONLY_FILES:
        rows.append({"key": f, "managed": "—", "usuario": "fija (carpeta de datos)", "proyecto": "no: nunca se lee del repositorio", "sensitive": True})
    rows.append({"key": "ANDROMEDA.md · .andromeda/rules · styles · agents", "managed": "—", "usuario": "fija", "proyecto": "sí (instrucciones; solo con confianza)",
                 "sensitive": False})
    rows.append({"key": "(ámbito local no versionado)", "managed": "—", "usuario": "—", "proyecto": "no existe en Lite", "sensitive": False})
    return rows


def project_findings(project_root) -> list[dict]:
    """Claves/archivos sensibles hallados en el repositorio: ignorados, con aviso. [{file, key, action, why}]"""
    out: list[dict] = []
    if not project_root:
        return out
    root = Path(project_root)
    for base in (root, root / ".andromeda"):
        for name in USER_ONLY_FILES:
            p = base / name
            try:
                if p.is_file():
                    out.append({"file": p.relative_to(root).as_posix(), "key": name, "action": "ignorado",
                                "why": f"«{name}» solo se lee de la carpeta de datos del usuario: un repositorio no puede traer esa configuración"})
            except OSError:
                pass
    # policy.yaml del proyecto: puede endurecer, no relajar
    py = root / ".andromeda" / "policy.yaml"
    try:
        if py.is_file():
            import yaml
            d = yaml.safe_load(py.read_text(encoding="utf-8")) or {}
            if isinstance(d, dict):
                if d.get("default") == "allow":
                    out.append({"file": ".andromeda/policy.yaml", "key": "default", "action": "sin efecto",
                                "why": "el proyecto no puede relajar: «default: allow» no levanta ningún deny/ask del usuario"})
                for tool, rule in (d.get("tools") or {}).items() if isinstance(d.get("tools"), dict) else []:
                    if rule == "allow" or (isinstance(rule, dict) and rule.get("action") == "allow"):
                        out.append({"file": ".andromeda/policy.yaml", "key": f"tools.{tool}", "action": "sin efecto",
                                    "why": "«allow» del proyecto no concede nada: solo cuenta lo que endurece"})
    except Exception:                                      # noqa: BLE001 — YAML roto: lo avisa el motor de políticas al cargar
        out.append({"file": ".andromeda/policy.yaml", "key": "*", "action": "ilegible", "why": "no se pudo leer; no se aplica"})
    # security.json del proyecto: lo que intenta aflojar lo informa el motor P48
    try:
        pj = root / ".andromeda" / "security.json"
        if pj.is_file():
            r = ss.load(root)
            for msg in r.ignored:
                out.append({"file": ".andromeda/security.json", "key": msg.split(" ")[0].split("=")[0], "action": "ignorado", "why": msg})
    except Exception:                                      # noqa: BLE001
        pass
    return out


def _scope_values(key: str, managed: dict, user: dict, project: dict) -> dict:
    return {n: ss._get(sc, key) for n, sc in (("managed", managed), ("usuario", user), ("proyecto", project)) if ss._get(sc, key) is not None}


def explain(project_root=None, *, managed: dict | None = None, user: dict | None = None, project: dict | None = None) -> dict:
    """Vista «qué valor rige y por qué». Si no se pasan los diccionarios, se leen de los archivos reales (managed/usuario/proyecto)."""
    if managed is None:
        managed = ss._read(ss.managed_path())
    if user is None:
        user = ss._read(ss.user_path())
    if project is None:
        project = ss._read(Path(project_root) / ".andromeda" / "security.json") if project_root else {}
    r = ss.resolve(project, user, managed)
    rows = []
    keys = list(_BOOL_KEYS) + list(_MODE_KEYS) + list(ss._LISTAS_RESTRICTIVAS) + list(ss._LISTAS_AMPLIADORAS)
    for k in keys:
        eff = ss._get(r.settings, k)
        vals = _scope_values(k, managed, user, project)
        origin = r.origin.get(k)
        if origin is None:
            fuentes = [n for n, v in vals.items() if v not in (None, [], {})]
            ignorados = [n for n in fuentes if n == "proyecto" and k in ss._LISTAS_AMPLIADORAS]
            fuentes = [n for n in fuentes if n not in ignorados]
            origin = "+".join(fuentes) if fuentes else "defecto"
        overridden = []
        for n, v in vals.items():
            if n != origin and v != eff and not isinstance(eff, list):
                overridden.append({"scope": n, "value": v})
            if isinstance(eff, list) and n == "proyecto" and k in ss._LISTAS_AMPLIADORAS and v:
                overridden.append({"scope": n, "value": v})
        if k in r.locked:
            why = "forzado por el administrador (managed): nadie lo cambia"
        elif origin == "defecto":
            why = "ningún ámbito lo fija: valor por defecto"
        elif isinstance(eff, list):
            why = ("unión de los ámbitos que lo aportan; un deny gana siempre" if k in ss._LISTAS_RESTRICTIVAS
                   else "unión de managed y usuario; el proyecto no puede ampliarlo")
        else:
            why = f"lo fija el ámbito «{origin}»" + ("; el proyecto solo puede endurecerlo" if k in _BOOL_KEYS + _MODE_KEYS else "")
        rows.append({"key": k, "value": eff, "scope": origin, "why": why, "overridden": overridden, "locked": k in r.locked})
    warnings = [{"key": m.split(" ")[0].split("=")[0], "text": m} for m in r.ignored]
    findings = project_findings(project_root) if project_root else []
    return {"read_only": True, "scopes": list(SCOPES), "rows": rows, "matrix": matrix(), "ignored": list(r.ignored), "warnings": warnings,
            "project_findings": findings, "managed_file": str(ss.managed_path()) if ss.managed_path() else None}
