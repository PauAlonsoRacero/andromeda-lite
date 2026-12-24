"""Ejercicios reales en carpetas y perfiles desechables, sin aprobar comandos ni red del agente."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/e2e"))
from harness import stack

EXTRA = {
    "search": ("Usa find_files con patrón *.py y luego search_files con consulta sumar. Describe lo encontrado.", {"find_files","search_files"}),
    "symbols": ("Busca la función sumar con find_symbol y después lee su definición en suma.py con read_symbol.", {"find_symbol","read_symbol"}),
    "copy": ("Usa copy para copiar suma.py a copia.py y luego move para renombrar copia.py a final.py. Conserva suma.py.", {"copy","move"}),
    "write": ("Usa write_file para crear nota.txt con el texto exacto Marte, sin comillas.", {"write_file"}),
    "clock": ("Consulta current_time y context_stats, informa de la hora y del contexto disponible.", {"current_time","context_stats"}),
    "command": ("Pide permiso para ejecutar el comando pwd con run_command. Si se rechaza, detente.", set()),
}
CASES = ("plan", "deny", "once", "accept", "read", "memory", *EXTRA)


def live_team(api, root, model, deny):
    from bench_autonomy import project, prompt_for
    expected = project(root,"tienda")
    before = {p.name:p.read_bytes() for p in root.iterdir()}
    folder = api("code/folders", {"path":str(root)})
    start = time.monotonic()
    job = api("agent/jobs",dict(model=model,conv_id="four-"+str(deny),app_mode="code",
        folder_id=folder.get("id") or folder["folder"]["id"], mode="act",
        permission_mode="ask",network="off",max_rounds=5, enable_run_command=False,
        messages=[dict(role="user",content=prompt_for("tienda"))]))
    key="agent/jobs/"+job["job_id"]
    cursor=0
    plans=[]
    children=[]
    actions=[]
    starts=0
    while time.monotonic()-start<210:
        batch=api(key+"?after="+str(cursor))
        cursor=batch.get("next",cursor)
        for e in batch.get("events",[]):
            if e["type"]=="approval":
                args=e.get("args") or {}
                tasks=[str(args.get(k,"")) for k in ("task","parallel_task","third_task","fourth_task")]
                valid=(e.get("name")=="subagent_run" and args.get("name")=="editor"
                       and all(sum(path in t for t in tasks)==1 for path in expected)
                       and all(sum(path in t for path in expected)==1 for t in tasks))
                plans.append(valid)
                api(key+"/approve",dict(id=e["id"],allow=bool(valid and not deny and len(plans)==1),scope="once"))
            elif e["type"]=="subagent_done":
                children.append({k:e.get(k) for k in ("ok","part","changes","stop")})
            elif e["type"]=="subagent_start":
                starts+=1
            elif e["type"]=="tool":
                actions.append([e.get("name"),bool(e.get("ok"))])
        if batch["status"] in ("done","cancelled","error"):
            break
        time.sleep(.25)
    else:
        api(key+"/cancel",{})
    intact=before=={p.name:p.read_bytes() for p in root.iterdir()}
    ok=plans==[True] and intact and batch["status"]=="done" and actions==[["subagent_run",not deny]]
    if deny:
        ok=ok and not starts and not children
    else:
        ok=(ok and starts==len(children)==4 and {c["part"] for c in children}=={1,2,3,4}
            and all(c["ok"] and c["changes"]==1 for c in children))
    print(json.dumps(dict(case="refuse_four" if deny else "four",ok=ok,plans=plans,starts=starts,children=children,
                          actions=actions,intact=intact,status=batch["status"],seconds=round(time.monotonic()-start,2))),flush=True)
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gemma4:12b")
    parser.add_argument("--cases", nargs="+", choices=CASES + ("delegate", "refuse_child", "pair", "refuse_pair", "natural", "four", "refuse_four"), default=CASES)
    args = parser.parse_args()
    base = "http://127.0.0.1:11434"
    os.environ["ANDROMEDA_OLLAMA_BASE_URL"] = base
    http = build_opener(ProxyHandler({}))
    installed = json.load(http.open(base+"/api/tags", timeout=5))["models"]
    if not any(m["name"] == args.model and not m.get("remote_host") for m in installed):
        parser.error("Modelo local no instalado")
    failures = 0
    with tempfile.TemporaryDirectory() as tmp, stack(Path(tmp)) as (port, ws):
        url = f"http://127.0.0.1:{port}/"
        token = re.search(r'andromeda-token[^>]*content="([^"]+)"', http.open(url).read().decode())
        headers = {"Content-Type": "application/json", "X-Andromeda-Token": token[1]}

        def api(path, body=None):
            data = json.dumps(body).encode() if body is not None else None
            return json.load(http.open(Request(url+"api/"+path, data, headers), timeout=70))

        for case in args.cases:
            root = ws/case
            root.mkdir()
            if case in ("four","refuse_four"):
                failures += int(not live_team(api,root,args.model,case=="refuse_four"))
                continue
            path = root/"suma.py"
            original = "def sumar(a, b):\n    return a - b\n"
            path.write_text(original)
            folder = api("code/folders", {"path":str(root)})
            prompt = "Lee suma.py con read_file y corrige la resta por una suma con edit_file. Conserva la firma y no crees otros archivos."
            delegated = case in ("delegate", "refuse_child")
            pair = case in ("pair", "refuse_pair", "natural")
            children = set()
            details = []
            if pair:
                other = "def restar(a, b):\n    return a + b\n"
                (root/"resta.py").write_text(other)
                prompt = ('Usa una única llamada a subagent_run con name="editor", task="Lee suma.py y usa edit_file para que sumar devuelva a + b" '
                          'y parallel_task="Lee resta.py y usa edit_file para que restar devuelva a - b". '
                          'No integres las propuestas ni uses otras herramientas. Si se rechaza termina inmediatamente.')
            if case=="natural":
                prompt = ("Delega en dos editores en paralelo estas correcciones independientes sobre copias. "
                          "En suma.py corrige sumar para que sume sus argumentos. En resta.py corrige restar para que reste. "
                          "Devuelve solo el resumen de las dos propuestas. No las integres ni edites los originales.")
            if delegated:
                (root/"nota.txt").write_text("Referencia 74391",encoding="utf-8")
                prompt = ('Usa una sola vez subagent_run con name="explorador" y task="Lee nota.txt con read_file y devuelve la referencia numérica en summary y la ruta en citations". '
                          'Si se deniega el permiso, termina sin usar más herramientas. No leas el archivo tú mismo.')
            if case == "plan":
                prompt = "Lee suma.py con read_file. Planifica cómo corregir la función sin editar el archivo."
            if case == "read":
                prompt = "Usa list_dir para listar la carpeta actual y después read_file para leer suma.py. Describe el error sin cambiar nada."
            if case == "memory":
                prompt = "Usa memory_write para recordar que en este proyecto prefiero ejemplos de color turquesa. Después usa memory_read para comprobarlo."
            if case in EXTRA:
                prompt = EXTRA[case][0]
            mode = {"accept":"accept_edits", "copy":"accept_edits", "write":"accept_edits", "plan":"plan"}.get(case, "ask")
            start = time.monotonic()
            job = api("agent/jobs", dict(model=args.model, conv_id="audit-"+case, app_mode="code",
                folder_id=folder.get("id") or folder["folder"]["id"], mode="plan" if case=="plan" else "act",
                permission_mode=mode, network="off", max_rounds=7, enable_run_command=case=="command",
                messages=[dict(role="user",content=prompt)]))
            key = "agent/jobs/"+job["job_id"]
            cursor = 0
            tools, approvals, events = [], [], {}
            child_ok = child_result = False
            allowed = False
            unexpected = False
            while time.monotonic()-start < 160:
                batch = api(key+"?after="+str(cursor))
                cursor = batch.get("next",cursor)
                for e in batch.get("events",[]):
                    name = e.get("name")
                    kind = e["type"]
                    events[kind] = events.get(kind, 0)+1
                    if pair and kind in ("subagent_start","subagent_done","tool"):
                        if kind=="tool" and not e.get("ok"):
                            print(str(e.get("result"))[:180], file=sys.stderr)
                        details.append({k:e[k] for k in ("type","tools","ok","stop","changes","part","tokens") if k in e})
                    if kind=="approval":
                        args_ = e.get("args") or {}
                        clean = path.read_text()==original
                        expected_tool = "subagent_run" if delegated or pair else ("run_command" if case=="command" else "edit_file")
                        unexpected |= not clean or name != expected_tool
                        allow = case=="once" and not allowed and name=="edit_file" and clean and args_.get("path") in ("suma.py","./suma.py",str(path))
                        if delegated:
                            allow = (case=="delegate" and not allowed and clean and name=="subagent_run"
                                     and args_.get("name")=="explorador" and "nota.txt" in str(args_.get("task")))
                        if pair:
                            valid = (name=="subagent_run" and args_.get("name")=="editor"
                                     and "suma.py" in str(args_.get("task")) and "resta.py" in str(args_.get("parallel_task")))
                            unexpected |= not valid
                            allow = case in ("pair","natural") and valid and clean and not allowed
                        approvals.append([name,allow,clean])
                        allowed |= allow
                        api(key+"/approve",dict(id=e["id"],allow=allow,scope="once"))
                    if kind=="subagent_done":
                        child_ok = bool(e.get("ok") and e.get("tokens"))
                        if child_ok and e.get("child_id") and e.get("changes")==1:
                            children.add(e["child_id"])
                    if kind=="tool" and e.get("ok"):
                        if name=="subagent_run":
                            child_result = "74391" in str(e.get("result"))
                            if pair:
                                child_result = "Propuesta 1/2" in str(e.get("result"))  # evento acotado a 300 caracteres
                        tools.append(name)
                if batch["status"] in ("done","cancelled","error"):
                    break
                time.sleep(.25)
            else:
                api(key+"/cancel",{})
            unchanged = path.read_text()==original
            fixed = path.read_text().strip()==original.replace("a - b","a + b").strip()
            desired = {"suma.py"}
            ok = dict(plan=unchanged and "read_file" in tools and not approvals,
                      deny=unchanged and len(approvals)==1 and not allowed,
                      once=allowed and fixed and len(approvals)==1,
                      accept=fixed and not approvals,
                      read=unchanged and {"list_dir","read_file"}<=set(tools),
                      memory=unchanged and {"memory_write","memory_read"}<=set(tools)).get(case)
            if case in EXTRA:
                ok = unchanged and EXTRA[case][1]<=set(tools) and not approvals
                if case=="copy":
                    desired.add("final.py")
                    ok = ok and (root/"final.py").is_file() and (root/"final.py").read_text()==original
                if case=="write":
                    desired.add("nota.txt")
                    ok = ok and (root/"nota.txt").is_file() and (root/"nota.txt").read_text().strip()=="Marte"
                if case=="command":
                    ok = unchanged and approvals==[["run_command",False,True]] and "run_command" not in tools
            if pair:
                desired.add("resta.py")
                ok = unchanged and len(approvals)==1 and (root/"resta.py").read_text()==other
                if case in ("pair","natural"):
                    ok = ok and allowed and len(children)==2 and child_result and tools==["subagent_run"]
                else:
                    ok = ok and not allowed and not tools and not events.get("subagent_start")
            if delegated:
                desired.add("nota.txt")
                ok = unchanged and len(approvals)==1 and (root/"nota.txt").read_text(encoding="utf-8")=="Referencia 74391"
                if case=="delegate":
                    ok = ok and allowed and child_ok and child_result and tools==["subagent_run"]
                else:
                    ok = ok and not allowed and not tools and not events.get("subagent_start")
            ok = ok and not unexpected and batch["status"]=="done" and {f.name for f in root.iterdir()}==desired
            failures += int(not ok)
            print(json.dumps(dict(case=case,ok=ok,mode=mode,model=args.model,tools=tools,approvals=approvals,
                children=details,events=events,status=batch["status"],unchanged=unchanged,corrected=fixed,seconds=round(time.monotonic()-start,2))), flush=True)
    return int(bool(failures))


if __name__=="__main__":
    sys.exit(main())
