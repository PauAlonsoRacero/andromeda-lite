"""P31 (WSL) y P38 (Docker) como runtimes del gateway MCP, con lanzadores simulados."""
import pytest

from app.core.platform import wsl
from app.mcp import runtimes as rt

IMG = "ghcr.io/org/mcp-fs@sha256:" + "a" * 64


def test_docker_flags_de_aislamiento():
    a = rt.build_docker_argv("docker", "fs", {"image": IMG, "args": ["--root", "/workspace"]}, workspace="/w", env_keys=["GITHUB_TOKEN"])
    s = " ".join(a)
    for f in ("--read-only", "--cap-drop ALL", "no-new-privileges", "--pids-limit 128", "--memory 512m", "--cpus 1",
              "--user 65534:65534", "--network none", "-v /w:/workspace:ro", "-e GITHUB_TOKEN"):
        assert f in s, f
    assert "ghp_" not in s and a[a.index(IMG) + 1:] == ["--root", "/workspace"]


def test_docker_escritura_solo_aprobada_y_red_allowlist():
    s = " ".join(rt.build_docker_argv("podman", "fs", {"image": IMG, "write": True, "network": "allowlist"}, workspace="/w"))
    assert ":ro" in s and "--network andromeda-mcp-fs-net" in s
    s2 = " ".join(rt.build_docker_argv("podman", "fs", {"image": IMG, "write": True}, workspace="/w", write_approved=True))
    assert "/w:/workspace:rw" in s2


@pytest.mark.parametrize("cfg", [{"image": "ghcr.io/org/mcp:latest"}, {"image": IMG, "mounts": ["/var/run/docker.sock:/var/run/docker.sock"]}])
def test_docker_rechaza_imagen_sin_digest_y_socket(cfg):
    with pytest.raises(rt.RuntimeError_):
        rt.build_docker_argv("docker", "x", cfg, workspace=None)


def test_wrap_y_limpieza():
    argv, cl = rt.wrap({"runtime": "docker", "image": IMG}, "fs", ["npx", "x"], workspace=None, which=lambda e: "/usr/bin/" + e if e == "podman" else None)
    assert argv[0] == "podman" and cl == [["podman", "kill", "andromeda-mcp-fs"], ["podman", "rm", "-f", "andromeda-mcp-fs"]]
    with pytest.raises(rt.RuntimeError_, match="no hay docker"):
        rt.wrap({"runtime": "docker", "image": IMG}, "fs", ["x"], workspace=None, which=lambda e: None)
    assert rt.wrap({}, "fs", ["npx", "x"], workspace=None) == (["npx", "x"], [])


class R:
    def __init__(self, out, code=0):
        self.stdout, self.returncode = out, code


def test_wsl_detect_utf16():
    d = wsl.detect(run=lambda a: R("Ubuntu\r\nandromeda-sandbox\r\n".encode("utf-16-le")))
    assert d == {"available": True, "distros": ["Ubuntu", "andromeda-sandbox"], "default": "Ubuntu"}
    assert not wsl.detect(run=lambda a: R(b"", 1))["available"]


def test_wsl_rutas_y_entorno_minimo():
    assert wsl.to_wsl_path(r"C:\Users\pau\proj") == "/mnt/c/Users/pau/proj"
    assert wsl.to_win_path("/mnt/d/datos/a.txt") == r"D:\datos\a.txt"
    a = wsl.build_argv("andromeda-sandbox", ["npx", "-y", "pkg@1.0.0", r"C:\w\x"], workspace="C:\\w")
    assert a[:6] == ["wsl.exe", "-d", "andromeda-sandbox", "--", "env", "-i"] and "/mnt/c/w/x" in a
    assert not any(x.startswith(("USERPROFILE", "APPDATA", "OPENAI")) for x in a)
    with pytest.raises(ValueError):
        wsl.build_argv("mal; rm -rf", ["x"])


def test_wsl_mirrored_y_doctor():
    assert wsl.is_mirrored_networking("[wsl2]\nnetworkingMode=mirrored\n")
    assert not wsl.is_mirrored_networking("[wsl2]\n")
    res = wsl.doctor(run=lambda a: R("Ubuntu\n".encode("utf-16-le")), wslconfig_text="")
    assert res[1][0] == "warn"


def test_windows_cmd_sin_metacaracteres():
    assert wsl.windows_cmd_shim(["npx", "-y", "pkg@1.0.0"]) == ["cmd.exe", "/c", "npx", "-y", "pkg@1.0.0"]
    for malo in ("a&calc", "x|y", "%PATH%", "a^b"):
        with pytest.raises(ValueError):
            wsl.windows_cmd_shim(["npx", malo])
