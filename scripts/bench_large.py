"""Prueba de reparación de cuatro módulos en copias de árboles de fuentes locales."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import sysconfig
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
CASES={
"andromeda":{
"backend/app/core/bm25.py":("K1 = 1.5","K1 = 5.1","restaura la constante K1 a 1.5"),
"backend/app/core/rerank.py":("0.8 * cobertura + 0.2 * cerca","0.2 * cobertura + 0.8 * cerca","en score da 80% de peso a cobertura y 20% a cerca"),
"backend/app/agent/tool_focus.py":("return names & focus","return names | focus","shortlist debe devolver la intersección de names y focus mediante &"),
"backend/app/code/session_tools.py":('return s or "sesion"','return s or "sin titulo"','en _slug usa sesion como valor de respaldo')},
"cpython":{
"colorsys.py":("m1 + (m2-m1)*hue*6.0","m1 + (m2-m1)*hue*3.0","en _v cambia el multiplicador de hue de 3.0 a 6.0"),
"token.py":("return x < NT_OFFSET","return x <= NT_OFFSET","en ISTERMINAL usa comparación estricta menor que NT_OFFSET"),
"fnmatch.py":("return match(name) is not None","return match(name) is None","fnmatchcase debe devolver si match(name) no es None"),
"html/__init__.py":("return '&' + s","return '#' + s","en _replace_charref conserva el prefijo & en vez de # al devolver la referencia desconocida")}}
def prepare(root,case):
    origin=ROOT if case=="andromeda" else Path(sysconfig.get_path("stdlib"))
    dirs=("backend/app","frontend/src","frontend/test","tests","cli","scripts") if case=="andromeda" else (".",)
    for folder in dirs:
        for directory,children,files in os.walk(origin/folder):
            children[:]=[c for c in children if c not in ("site-packages","__pycache__","node_modules","dist","build") and not c.startswith(".")]
            for file in files:
                p=Path(directory)/file
                if p.suffix not in (".py",".js",".jsx",".mjs",".css") or p.is_symlink() or not p.is_file():
                    continue
                dest=root/p.relative_to(origin)
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(p,dest)
    expected={}
    for rel,(good,bad,_) in CASES[case].items():
        p=root/rel
        source=p.read_text()
        if source.count(good)!=1:
            raise ValueError(f"Referencia incompatible: {rel}")
        expected[rel]=source
        p.write_text(source.replace(good,bad))
    return expected

def snapshot(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()}

def request(case):
    return "Corrige el proyecto en copias y devuelve solo el resumen. No integres. Cambia solo lo indicado. "+"; ".join(f"En {path}, {goal}" for path,(_,_,goal) in CASES[case].items())+". Si se deniega detente."

if __name__=="__main__":
    from bench_autonomy import bench
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos",nargs="+",choices=list(CASES),default=list(CASES))
    parser.add_argument("--verbose",action="store_true")
    args=parser.parse_args()
    passed=True
    for case in args.repos:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.update(HOME=tmp,ANDROMEDA_ENVIRONMENT="test",ANDROMEDA_DATA_DIR=tmp+"/data",ANDROMEDA_SECRETS_BACKEND="file")
            root=Path(tmp).resolve()/"ws"
            root.mkdir()
            expected=prepare(root,case)
            before=snapshot(root)
            meta=dict(files=len(before),size=sum((root/k).stat().st_size for k in before))
            passed &= asyncio.run(bench(root,case,False,args.verbose,large=(expected,before,request(case),meta,snapshot)))
    sys.exit(int(not passed))
