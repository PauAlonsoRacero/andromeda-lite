"""policy.py — política determinista por proyecto (Fase 5.1).

Se guarda EN EL EQUIPO (directorio de datos), nunca en el repo del usuario: un repo malicioso no puede traer su propia política.
Formato: {tools:{allow,deny}, paths:{allow_write,deny_write}, commands:{deny}} con nombres, grupos (@lectura, @escritura, @mcp, @red)
y globs; las rutas se resuelven siguiendo symlinks; máximo 100 reglas.

Orden de evaluación (lo aplica `PermissionEngine.decide`):  deny  >  turno contaminado  >  allow  >  modo de permisos.
· `deny` vale también en modo «aceptar ediciones» y para herramientas MCP.
· `allow` solo reduce preguntas de lo que YA sería preguntable; nunca salta el turno contaminado ni un bloqueo duro del motor.
· Regla de Dos: datos privados + contenido no fiable + acción externa nunca juntos sin aprobación.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAX_RULES = 100
GROUPS = {
    "@lectura": {"read_file", "search_files", "list_dir", "find_files", "find_symbol", "read_symbol", "read_document", "leer_documento",
                 "buscar_en_documentos", "grep_en_documentos", "query_data", "read_tool_result", "context_stats", "memory_read", "memory_search", "search_chats"},
    "@escritura": {"write_file", "edit_file", "apply_patch", "move", "copy", "delete", "create_document", "edit_document", "create_presentation", "memory_write", "memory_edit", "memory_forget", "edit_memory", "memory_create", "memory_replace", "artifact_create", "artifact_patch", "artifact_export", "env_create_blueprint", "env_patch_section"},
    "@red": {"fetch_url", "web_search"},
    "@comandos": {"run_command", "cli", "command_stop", "run_analysis"},    # NEW-51: run_analysis ejecuta código (sandbox sin red). HAR-A03: command_stop detiene lo lanzado por run_command; cli (H4): CLI con perfil en sandbox; las reglas «commands» también le aplican
}
_PATH_KEYS = ("path", "src", "dst")


def _fold(s: str) -> str:
    """SA2-05: en macOS el disco no distingue mayúsculas ni la normalización Unicode, y `fnmatch` sí (en Windows ya pliega
    `normcase`): `deny_write: [".env"]` no paraba `.ENV`, que es el mismo archivo."""
    if sys.platform != "darwin":
        return s
    import unicodedata
    return unicodedata.normalize("NFC", s).casefold()


def _command_forms(cmd) -> list[str]:
    """SA2-05: formas de un comando para `commands.deny`: el texto tal cual, con el programa sin ruta (`/usr/bin/git push` →
    `git push`) y las órdenes que lanza por debajo (`env git push`, `sh -c "git push"`, `find -exec …`)."""
    base = " ".join(str(cmd).split()).lower()
    forms = [base]
    try:
        from app.execution.commands import _inner_commands, _norm_bin, parse_command
        pend, vistos = [parse_command(str(cmd))], 0
        while pend and vistos < 16:
            argv = pend.pop()
            vistos += 1
            forms.append(" ".join([_norm_bin(argv[0]), *argv[1:]]).lower())
            pend.extend(_inner_commands(argv))
    except Exception:                                    # noqa: BLE001 — comando mal formado: se evalúa el texto tal cual
        pass
    return list(dict.fromkeys(forms))


class PolicyError(ValueError):
    pass


def _lst(v, what: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() and len(x) <= 200 for x in v):
        raise PolicyError(f"{what}: debe ser una lista de textos no vacíos (≤200 caracteres)")
    return [x.strip() for x in v]


@dataclass(frozen=True)
class ProjectPolicy:
    tools_allow: tuple[str, ...] = ()
    tools_deny: tuple[str, ...] = ()
    allow_write: tuple[str, ...] = ()
    deny_write: tuple[str, ...] = ()
    commands_deny: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, d: dict | None) -> ProjectPolicy:
        d = d or {}
        if not isinstance(d, dict):
            raise PolicyError("la política debe ser un objeto")
        t, p, c = d.get("tools") or {}, d.get("paths") or {}, d.get("commands") or {}
        pol = cls(tuple(_lst(t.get("allow"), "tools.allow")), tuple(_lst(t.get("deny"), "tools.deny")),
                  tuple(_lst(p.get("allow_write"), "paths.allow_write")), tuple(_lst(p.get("deny_write"), "paths.deny_write")),
                  tuple(_lst(c.get("deny"), "commands.deny")))
        if pol.count() > MAX_RULES:
            raise PolicyError(f"demasiadas reglas ({pol.count()}); máximo {MAX_RULES}")
        for g in pol.tools_allow + pol.tools_deny:
            if g.startswith("@") and g not in GROUPS and g != "@mcp":
                raise PolicyError(f"grupo desconocido: {g} (existen: {', '.join(sorted(GROUPS))}, @mcp)")
        return pol

    def to_dict(self) -> dict:
        return {"tools": {"allow": list(self.tools_allow), "deny": list(self.tools_deny)},
                "paths": {"allow_write": list(self.allow_write), "deny_write": list(self.deny_write)},
                "commands": {"deny": list(self.commands_deny)}}

    def count(self) -> int:
        return len(self.tools_allow) + len(self.tools_deny) + len(self.allow_write) + len(self.deny_write) + len(self.commands_deny)

    # ── coincidencias ───────────────────────────────────────────────────────
    @staticmethod
    def _tool_match(pat: str, name: str) -> bool:
        if pat == "@mcp":
            return name.startswith("mcp__")
        if pat.startswith("@"):
            return name in GROUPS.get(pat, set())
        return fnmatch.fnmatchcase(name, pat)

    def _tools(self, pats: tuple[str, ...], name: str) -> str | None:
        return next((p for p in pats if self._tool_match(p, name)), None)

    @staticmethod
    def resolve(root: Path, rel: str) -> str:
        """Ruta relativa al proyecto, con symlinks resueltos. Fuera del proyecto → ruta absoluta (nunca casa con globs relativos)."""
        try:
            base = Path(root).resolve()
            full = (base / rel).resolve() if not os.path.isabs(rel) else Path(rel).resolve()
            return full.relative_to(base).as_posix()
        except (OSError, ValueError):
            return "/" + str(rel).replace("\\", "/").lstrip("/")

    def _paths(self, pats: tuple[str, ...], root: Path, args: dict) -> str | None:
        for k in _PATH_KEYS:
            if k in args:
                rp = _fold(self.resolve(root, str(args[k])))
                for p in pats:
                    p = _fold(p.replace("\\", "/"))
                    if fnmatch.fnmatch(rp, p) or (p.endswith("/**") and rp.startswith(p[:-2])) or rp == p.rstrip("/"):
                        return p
        return None

    def _command(self, args: dict) -> str | None:
        formas = _command_forms(args.get("command", ""))
        for p in self.commands_deny:
            pl = p.lower()
            if any(fnmatch.fnmatch(cmd, pl) or cmd == pl or cmd.startswith(pl.rstrip("*").rstrip() + " ") for cmd in formas):
                return p
        return None

    # ── evaluación ──────────────────────────────────────────────────────────
    def denies(self, name: str, args: dict, root: Path, *, writes: bool) -> str | None:
        """Motivo si una regla DENY aplica (vale en cualquier modo y para MCP). None si no."""
        if (p := self._tools(self.tools_deny, name)):
            return f"política del proyecto: tools.deny «{p}»"
        if name in ("run_command", "cli") and (p := self._command(args)):
            return f"política del proyecto: commands.deny «{p}»"
        if writes and (p := self._paths(self.deny_write, root, args)):
            return f"política del proyecto: paths.deny_write «{p}»"
        if writes and (why := self._self_protected(root, args)):
            return f"AND-71: {why}"
        return None

    @staticmethod
    def _self_protected(root: Path, args: dict) -> str | None:
        """AND-71: el agente no edita su propia política, memoria ni configuración de seguridad (la aprobación es externa a la sesión)."""
        try:
            from app.core.egress_bridge import bridge, mode
            if mode() == "off":
                return None
            for k in _PATH_KEYS:
                if k in args:
                    full = Path(args[k]) if os.path.isabs(str(args[k])) else Path(root) / str(args[k])
                    if (why := bridge().protected_reason(full)):
                        return why
        except Exception:                                    # noqa: BLE001 — si el puente falla, no se abre nada: se deja al resto del motor
            return None
        return None

    def allows(self, name: str, args: dict, root: Path, *, writes: bool) -> str | None:
        """Motivo si una regla ALLOW cubre la acción. Un allow de ruta solo cubre herramientas de escritura."""
        if (p := self._tools(self.tools_allow, name)):
            if writes and self.allow_write and not self._paths(self.allow_write, root, args):
                return None                                       # allow de herramienta + ruta fuera de allow_write → no reduce preguntas
            return f"política del proyecto: tools.allow «{p}»"
        if writes and self.allow_write and (p := self._paths(self.allow_write, root, args)):
            return f"política del proyecto: paths.allow_write «{p}»"
        return None

    def explain(self, name: str, args: dict, root: Path, *, writes: bool) -> dict:
        d, a = self.denies(name, args, root, writes=writes), self.allows(name, args, root, writes=writes)
        return {"tool": name, "would_block": bool(d), "reason": d or a or "", "would_allow": bool(a and not d)}


class PolicyStore:
    """Una política por carpeta de proyecto, en `policies.json` del directorio de datos (clave: ruta resuelta)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    @staticmethod
    def _key(folder) -> str:
        return os.path.normcase(str(Path(folder).resolve()))

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, folder) -> ProjectPolicy:
        try:
            return ProjectPolicy.from_dict(self._load().get(self._key(folder)))
        except PolicyError:
            return ProjectPolicy(tools_deny=("*",))              # política corrupta → falla cerrado, no abierto

    def put(self, folder, data: dict) -> ProjectPolicy:
        pol = ProjectPolicy.from_dict(data)                      # valida antes de guardar
        d = self._load()
        d[self._key(folder)] = pol.to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(d, ensure_ascii=False, indent=1))
        return pol


def digest(pol: ProjectPolicy) -> str:
    return hashlib.sha256(json.dumps(pol.to_dict(), sort_keys=True).encode()).hexdigest()[:12]


@dataclass
class TwoRule:
    """Regla de Dos: en un mismo turno no pueden juntarse (A) datos privados, (B) contenido no fiable y (C) una acción externa
    sin aprobación. Se alimenta desde el motor de permisos."""
    private: bool = False
    untrusted: bool = False
    notes: list[str] = field(default_factory=list)

    def external_action_needs_approval(self) -> bool:
        return self.private and self.untrusted
