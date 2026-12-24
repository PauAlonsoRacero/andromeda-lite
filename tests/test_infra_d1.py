"""Fase D1 — F24, F25, F27, F28: infraestructura de despliegue (comprobaciones estáticas sobre los archivos)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "deploy" / "k8s"


def docs(name):
    return [d for d in yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")) if d]


def deployment(name, kind="Deployment"):
    return next(d for d in docs(name) if d["kind"] == kind)


# ── F24 ─────────────────────────────────────────────────────────────────────
def test_f24_backend_una_replica_recreate_con_volumen_y_fs_de_solo_lectura():
    dep = deployment("30-backend.yaml")
    assert dep["spec"]["replicas"] == 1
    assert dep["spec"]["strategy"]["type"] == "Recreate"
    pod = dep["spec"]["template"]["spec"]
    c = pod["containers"][0]
    mounts = {m["mountPath"] for m in c["volumeMounts"]}
    assert {"/app/data", "/tmp"} <= mounts
    assert c["securityContext"]["readOnlyRootFilesystem"] is True
    vols = {v["name"]: v for v in pod["volumes"]}
    assert any("persistentVolumeClaim" in v for v in vols.values())
    assert any("emptyDir" in v for v in vols.values())
    assert any(d["kind"] == "PersistentVolumeClaim" for d in docs("30-backend.yaml"))


def test_f24_sin_hpa_ni_pdb_en_el_kustomization_de_lite():
    k = yaml.safe_load((K8S / "kustomization.yaml").read_text(encoding="utf-8"))
    assert not any("hpa" in r or "pdb" in r for r in k["resources"])
    assert (K8S / "examples-pro" / "60-hpa.yaml").exists()
    assert not (K8S / "60-hpa.yaml").exists()


def test_f24_uid_coincide_con_el_usuario_de_la_imagen():
    df = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 1000" in df or "USER andromeda" in df
    assert "chown" in df and "/app/data" in df
    dep = deployment("30-backend.yaml")
    assert dep["spec"]["template"]["spec"]["securityContext"]["runAsUser"] == 1000


# ── F25 ─────────────────────────────────────────────────────────────────────
def test_f25_nginx_limite_de_subida_cabeceras_y_timeouts():
    conf = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "client_max_body_size 16m" in conf
    for h in ("Content-Security-Policy", "X-Content-Type-Options", "frame-ancestors"):
        assert h in conf
    import re
    assert re.search(r'proxy_set_header\s+Connection\s+""', conf)
    assert "proxy_read_timeout 300s" not in conf          # los bucles largos van como trabajos asíncronos
    assert "listen 8080" in conf                          # sin root no se puede abrir el 80


def test_f25_imagen_de_nginx_sin_privilegios_y_fijada():
    df = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "nginxinc/nginx-unprivileged:1.31.7-alpine3.24" in df
    assert "nginx:alpine" not in df


# ── F27 ─────────────────────────────────────────────────────────────────────
def test_f27_compose_de_lite_sin_variables_pro_y_con_healthcheck():
    c = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env = " ".join(c["services"]["backend"]["environment"])
    assert "MAX_PARALLEL_SPECIALISTS" not in env and "MLOPS_ENABLED" not in env
    dep = c["services"]["frontend"]["depends_on"]
    assert dep["backend"]["condition"] == "service_healthy"
    assert "healthcheck" in c["services"]["backend"]


def test_f27_makefile_sin_docker_compose_v1_ni_modelos_fijos():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "docker-compose" not in mk
    assert "docker exec andromeda-ollama" not in mk
    for obsoleto in ("phi3.5", "mistral:7b", "qwen2.5-coder:7b"):
        assert obsoleto not in mk
    assert "|| true" not in mk


def test_f27_telemetria_es_local():
    from app.config import Settings
    assert "traces.db" in Settings.model_fields["telemetry_db_path"].default_factory()
    txt = (ROOT / "docs" / "privacidad-telemetria.md").read_text(encoding="utf-8")
    assert "no sale de tu equipo" in txt


# ── F28 ─────────────────────────────────────────────────────────────────────
def test_f28_ollama_fijado_y_politica_de_red_explicita():
    o = deployment("20-ollama.yaml")
    img = o["spec"]["template"]["spec"]["containers"][0]["image"]
    assert ":latest" not in img and img.startswith("ollama/ollama:0.")
    pol = deployment("90-networkpolicy.yaml", "NetworkPolicy")
    texto = (K8S / "90-networkpolicy.yaml").read_text(encoding="utf-8")
    assert "namespaceSelector: {}" not in texto
    ing = pol["spec"]["ingress"][0]["from"]
    assert any("namespaceSelector" in f and f["namespaceSelector"].get("matchLabels") for f in ing)
    assert "egress-web" in texto or (K8S / "examples-pro" / "91-egress-web.yaml").exists()


def test_ingress_no_reescribe_la_ruta_de_la_api():
    ing = deployment("50-ingress.yaml", "Ingress")
    assert "nginx.ingress.kubernetes.io/rewrite-target" not in ing["metadata"].get("annotations", {})


def test_sin_or_true_en_scripts_ni_workflows():
    import re
    from _arbol import archivos
    ignorar = {"node_modules", ".git", "dist", "__pycache__", "results"}
    candidatos = []
    # Un solo recorrido con poda (antes 8 `rglob` sobre 74 k archivos: 125 s).
    for f in archivos(ROOT, ("*.sh", "*.command", "*.bat", "*.ps1", "Makefile", "*.yml", "*.yaml", "*.md"), podar=("results",)):
        # config/plugins/claude: plugins de Anthropic copiados SIN modificar (Apache-2.0); no son scripts de Andromeda
        if ignorar & set(f.parts) or f.name in ("CHANGELOG.md",) or f.parts[-2:] == ("tests", f.name) or \
           "/config/plugins/claude/" in f.as_posix() or \
           f.name == "Andromeda_Master.md" or {"master", "prompts"} & set(f.parts[-2:-1]):   # el maestro CITA el hallazgo S8, no lo ejecuta
            continue
        candidatos.append(f)
    malos = [str(f.relative_to(ROOT)) for f in candidatos
             if re.search(r"\|\|\s*true\b", f.read_text(encoding="utf-8", errors="ignore"))
             and f.name not in ("ruff.toml", "NOTAS-FASES.md", "v1.2.0-NOTAS-FASES.md", "CHANGELOG-hasta-1.3.md")]
    assert not malos, malos
