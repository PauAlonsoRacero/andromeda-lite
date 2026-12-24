"""Empaqueta las dependencias opcionales ya instaladas en el entorno de build."""

from importlib.metadata import distribution
import hashlib
import json
from pathlib import Path
import platform
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = (
    "faster-whisper", "ctranslate2", "onnxruntime", "av", "tokenizers", "huggingface-hub", "hf-xet",
    "pdfplumber", "pdfminer.six", "pypdfium2", "numpy", "coloredlogs", "humanfriendly", "flatbuffers", "protobuf",
    "sympy", "mpmath", "tqdm", "filelock", "fsspec",
    "trafilatura", "justext", "htmldate", "courlan", "dateparser", "tld", "tzlocal",
)


def main(output: Path) -> None:
    seen: set[str] = set()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in PACKAGES:
            dist = distribution(name)
            for relative in dist.files or []:
                if ".." in relative.parts or "__pycache__" in relative.parts or not relative.parts:
                    continue
                actual = dist.locate_file(relative)
                entry = "site-packages/" + relative.as_posix()
                if actual.is_file() and entry not in seen:
                    archive.write(actual, entry)
                    seen.add(entry)
        catalog = ROOT / "config" / "plugins" / "claude"
        for path in sorted(catalog.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store":
                archive.write(path, "claude/" + path.relative_to(catalog).as_posix())
    with output.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest = {
        "filename": output.name,
        "sha256": digest,
        "python": list(sys.version_info[:2]),
        "architecture": platform.machine(),
    }
    (ROOT / "packaging" / "macos-extras.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
