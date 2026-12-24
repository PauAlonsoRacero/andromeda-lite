"""Prueba de integración local, sin modelos simulados. Solo usa datos temporales."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from harness import stack

ART = {
    'slides': ('/slides/0/title','Marte'),
    'docs': ('/blocks/0/text','Marte'),
    'sheet': ('/rows/0/0','Marte'),
    'design': ('/artboards/0/name','Marte'),
    'data': ('/widgets/0/title','Marte'),
    'page': ('/html','<main>Marte</main>'),
    'whiteboard': ('/nodes',[dict(id='n1',kind='note',text='Marte',x=40,y=40,w=180,h=80,color='#fff3bf')]),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', default='gemma4:12b')
    parser.add_argument('--cases', nargs='+', choices=['prompt','file','code','cli',*ART], default=['prompt','file','code','slides','cli'])
    parser.add_argument('--ask-stdin',action='store_true',help='Una consulta en un perfil temporal')
    args = parser.parse_args()
    prompt = None
    if args.ask_stdin:
        prompt=sys.stdin.read(32001)
        if not prompt.strip() or len(prompt)>32000:
            print(json.dumps({"error":"La consulta debe tener entre 1 y 32000 caracteres"}))
            return 2
        args.cases=['cli']
    base = 'http://127.0.0.1:11434'
    os.environ['ANDROMEDA_OLLAMA_BASE_URL'] = base
    http = build_opener(ProxyHandler({}))
    try:
        installed = json.load(http.open(base+'/api/tags',timeout=6))['models']
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": "Ollama no disponible en 127.0.0.1:11434", "detail": str(exc)[:160]}))
        return 1
    model = next((m for m in installed if m['name']==args.model and not m.get('remote_host')), None)
    if not model:
        print(json.dumps({"error": "Modelo local no instalado", "model": args.model}))
        return 2
    def emit(**kw):
        print(json.dumps(kw,ensure_ascii=False),flush=True)
    if not args.ask_stdin:
        emit(model=args.model,digest=model['digest'],ollama=json.load(http.open(base+'/api/version',timeout=6)))
    failures = 0
    with tempfile.TemporaryDirectory() as tmp, stack(Path(tmp)) as (port, ws):
        url = f'http://127.0.0.1:{port}'
        html = http.open(url+'/').read().decode()
        match = re.search(r'andromeda-token[^>]*content="([^"]+)"',html)
        headers = {'Content-Type':'application/json'}
        if match:
            headers['X-Andromeda-Token']=match[1]
        def api(path, body=None):
            data = json.dumps(body).encode() if body is not None else None
            return json.load(http.open(Request(url+'/api/'+path,data,headers),timeout=130))
        def job(prompt,conv,**extra):
            start=api('agent/jobs',dict(model=args.model,mode='act',conv_id=conv,network='off',
                memory_mode='history_no_memory',max_rounds=6,enable_run_command=False,
                messages=[dict(role='user',content=prompt)],**extra))
            key='agent/jobs/'+start['job_id']
            cursor = 0
            deadline=time.monotonic()+210
            while time.monotonic()<deadline:
                poll=api(key+'?after='+str(cursor))
                cursor=poll.get('next',cursor)
                approved=False
                for e in poll.get('events',[]):
                    if e['type']=='approval' and e.get('name')=='artifact_patch' and case in ART:
                        api(key+'/approve',dict(id=e['id'],allow=True,scope='once'))
                        approved=True
                    if e['type'] in ('tool','error','warning','approval','phase_route'):
                        emit(event=e['type'],tool=e.get('name'),ok=e.get('ok'),key=e.get('key'))
                        if e.get("name") == "artifact_patch" and e.get("ok") is False:
                            emit(patch_error=str(e.get("result") or e.get("error"))[:240],ops=str((e.get("args") or {}).get("ops"))[:260])
                if poll['status'] in ('done','error','cancelled'):
                    emit(status=poll['status'],text=str((poll.get('result') or {}).get('text',''))[:260])
                    return poll['status']=='done'
                if poll['status']=='waiting_approval' and not approved:
                    break
                time.sleep(.5)
            api(key+'/cancel',{})
            return False
        for case in args.cases:
            t=time.monotonic()
            ok=False
            try:
                if case=='cli':
                    cli = Path(__file__).resolve().parents[1] / 'cli/andromeda_cli.py'
                    proc = subprocess.run([sys.executable,str(cli),'-p','--url',url,'--model',args.model,
                        '--output-format','json'],
                        cwd=tmp, env={**os.environ,'HOME':tmp,'ANDROMEDA_DATA_DIR':str(Path(tmp)/'data'),'ANDROMEDA_TOKEN':headers.get('X-Andromeda-Token','')}, input=prompt or 'Responde únicamente con el resultado de 17 + 25 en cifras.',capture_output=True,text=True,timeout=125)
                    reply = json.loads(proc.stdout)
                    if args.ask_stdin:
                        emit(**reply)
                        return proc.returncode
                    emit(cli_result=reply.get('result','')[:120],errors=reply.get('errors'))
                    ok=proc.returncode==0 and not reply['is_error'] and '42' in reply['result']
                elif case=='prompt':
                    out=api('improve',dict(prompt='dame ideas para organizar mis notas de estudio',model=args.model))
                    emit(proposal=out.get('improved'),model=out.get('model'))
                    ok=bool(out.get('improved')) and out.get('model')==args.model
                elif case=='file':
                    out=api('improve/file',dict(draft='color = "rojo"',instruction='Cambia rojo por azul y conserva las comillas dobles.',model=args.model))
                    emit(proposed_file=out.get('draft'))
                    ok=out.get('draft','').strip()=='color = "azul"'
                elif case=='code':
                    root=ws/'demo'
                    root.mkdir(exist_ok=True)
                    path=root/'suma.py'
                    path.write_text('def sumar(a, b):\n    return a - b\n')
                    folder=api('code/folders',dict(path=str(root)))
                    done=job('Lee suma.py y corrige la resta por una suma con edit_file. Conserva la firma y no crees otros archivos.','lab-code',
                        folder_id=folder.get('id') or folder['folder']['id'],permission_mode='accept_edits',app_mode='code')
                    emit(file=path.read_text()[:250])
                    ok=done and path.read_text().strip()=='def sumar(a, b):\n    return a + b' and len(list(root.iterdir()))==1
                else:
                    art=api('art',dict(type=case,template='blank',title='Planetas'))
                    aid=art['id']
                    field,expected=ART[case]
                    op=dict(op='set',path=field,value=expected)
                    if case=='sheet':
                        op=dict(op='cell_set',ref='A1',value='Marte')
                    request=f'Edita el artefacto con id {aid}. Lee con artifact_read y usa artifact_patch con esta operación exacta: {json.dumps(op)}.'
                    done=job(request,'artifact:'+aid,artifact_id=aid,app_mode='chat')
                    updated=api('art/'+aid)
                    value=updated['content']
                    for key in field.strip('/').split('/'):
                        value=value[int(key) if key.isdigit() else key]
                    if case=='whiteboard':
                        value=value[0]['text'] if value else None
                        expected='Marte'
                    emit(field=field,value=str(value)[:100],revision=updated['revision'])
                    ok=done and updated['revision']>art['revision'] and value==expected
            except Exception as exc:
                emit(error=str(exc)[:220],detail=exc.read().decode()[:250] if hasattr(exc,'read') else '')
            if args.ask_stdin:
                return 1
            emit(case=case,ok=ok,seconds=round(time.monotonic()-t,2))
            failures+=int(not ok)
    return int(bool(failures))

if __name__=='__main__':
    sys.exit(main())
