"""skills/importer.py — importador seguro de skills (P65), sobre spec.inspect_zip (zip-slip, symlinks, tamaños, ratio,
escáner) que ya existía.

Añade: CLASIFICACIÓN por componente sin ejecutar nada, PROCEDENCIA (sha256 + origen + fecha) y la regla de que las
herramientas declaradas son SOLICITUDES, no permisos concedidos.
  bloqueado     errores de validación o del zip, o hallazgos de severidad alta en el escáner
  no_soportado  pide herramientas que Andromeda no tiene (se dice cuáles) o el formato no se puede cargar
  adaptable     carga, pero con avisos: formato antiguo, sin licencia, scripts (no se ejecutan), cuerpo largo
  compatible    lo demás
La desinstalación es reversible: borrar deja una instantánea (`/api/skills/user/{id}/restore`).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from app.skills import spec


def classify(info: dict, known_tools: set[str] | None = None) -> dict:
    motivos, componentes = [], []
    if not info.get("ok"):
        return {"class": "bloqueado", "reasons": info.get("errors") or ["no válida"], "components": []}
    if (info.get("scan") or {}).get("high"):
        return {"class": "bloqueado", "reasons": [f"{info['scan']['high']} hallazgo(s) de severidad alta en el escáner"],
                "components": []}
    pedidas = info.get("allowed_tools") or []
    if known_tools is not None:
        faltan = sorted(t for t in pedidas if t not in known_tools)
        if faltan:
            componentes.append({"component": "allowed-tools", "status": "no_soportado", "detail": ", ".join(faltan)})
    if info.get("scripts"):
        componentes.append({"component": "scripts", "status": "adaptable",
                            "detail": f"{len(info['scripts'])} script(s): no se ejecutan; se ofrecen como texto"})
    if not info.get("license"):
        motivos.append("sin licencia declarada: revisa si puedes usarla")
    if any("formato antiguo" in w for w in info.get("warnings") or []):
        motivos.append("formato antiguo: se migrará al estándar")
    if any("tokens" in w or "líneas" in w for w in info.get("warnings") or []):
        motivos.append("cuerpo largo: solo se carga al activarse")
    if any(c["status"] == "no_soportado" for c in componentes):
        clase = "no_soportado"
    elif motivos or componentes:
        clase = "adaptable"
    else:
        clase = "compatible"
    return {"class": clase, "reasons": motivos, "components": componentes,
            "requested_tools": pedidas, "note": "Las herramientas pedidas son solicitudes: se conceden con los permisos normales."}


def inspect(data: bytes, known_tools: set[str] | None = None) -> dict:
    info = spec.inspect_zip(data)
    if info.get("ok"):
        try:                                               # leer licencia y allowed-tools del SKILL.md (sin extraer)
            import io
            import zipfile
            z = zipfile.ZipFile(io.BytesIO(data))
            raw = z.read(f"{info['name']}/SKILL.md").decode("utf-8", "replace")
            pr = spec.parse_text(raw, info["name"])
            if pr.skill:
                info["license"] = pr.skill.get("license", "")
                info["allowed_tools"] = pr.skill.get("allowed_tools", [])
                info["policy"] = describe_parsed(pr.skill, imported=True)       # NEW-41/62: se enseña ANTES de instalar
        except (KeyError, ValueError):
            pass
    info["sha256"] = hashlib.sha256(data).hexdigest()
    info["classification"] = classify(info, known_tools)
    return info


def describe_parsed(d: dict, *, imported: bool) -> dict:
    """Política (invocación, ejecución, red) de una skill aún no instalada. Una importada sin red declarada no tiene red."""
    from types import SimpleNamespace

    from app.skills import policy
    meta = dict(d.get("metadata") or {})
    if imported:
        meta.setdefault("andromeda-origin", "imported")
    return policy.describe(SimpleNamespace(metadata=meta, allowed_tools=d.get("allowed_tools") or [],
                                           description=d.get("description", ""), plugin=""))


def update_review(old_skill, new_policy: dict, *, old_origin: dict | None = None, new_integrity: dict | None = None,
                  new_tools: list | None = None) -> dict:
    """NEW-41/60: qué AMPLÍA o cambia de dueño la versión nueva respecto a la instalada. Vacío = nada que revisar.
    Red (destinos o métodos nuevos), invocación (de «solo usuario» a modelo), herramientas pedidas nuevas y cambio de
    publicante/clave de firma (una firma nueva de OTRA identidad no es una actualización transparente)."""
    from app.skills import policy
    mas = {}
    net = policy.network_diff(policy.effective_network(old_skill), new_policy.get("network_effective"))
    if net:
        mas["network"] = net
    antes, ahora = policy.invocation(old_skill), new_policy.get("invocation")
    if antes == "user" and ahora in ("model", "both"):
        mas["invocation"] = [antes, ahora]
    if new_tools is not None:
        nuevas = sorted(set(map(str, new_tools)) - set(map(str, getattr(old_skill, "allowed_tools", None) or [])))
        if nuevas:
            mas["tools"] = nuevas
    if old_origin and old_origin.get("key_id") and new_integrity is not None \
            and (new_integrity.get("key_id"), new_integrity.get("publisher")) != (old_origin.get("key_id"), old_origin.get("publisher")):
        mas["publisher"] = [old_origin.get("publisher") or old_origin.get("key_id"),
                            new_integrity.get("publisher") or new_integrity.get("key_id") or "sin firma"]
    return mas


def record_provenance(data_dir: Path, skill_id: str, sha256: str, source: str, classification: str) -> dict:
    p = Path(data_dir) / "skills_provenance.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d[skill_id] = {"sha256": sha256, "source": source[:300], "imported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "class": classification}
    p.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
    _awt(p, json.dumps(d, ensure_ascii=False, indent=1))
    return d[skill_id]


def provenance(data_dir: Path, skill_id: str) -> dict | None:
    try:
        return json.loads((Path(data_dir) / "skills_provenance.json").read_text(encoding="utf-8")).get(skill_id)
    except (OSError, ValueError):
        return None
