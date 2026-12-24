import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from app.agent.loop import AgentLoop,ModelReply
from app.agent.jobs import Job
from app.agent.tools import ToolContext,default_registry
from app.core.workspace import Workspace
from app.agent.step_power import fits
from app.agent.tool_prune import nombradas
from app.core.runs.mailbox import Mailbox
from app.skills.loader import SkillRegistry


def test_receipt(tmp_path):
    mb=Mailbox("case")
    calls=[]
    async def chat(messages,opts):
        calls.append(list(messages))
        if len(calls)==1:
            mb.post("add_context","azul",msg_id="a")
            mb.post("add_context","breve",msg_id="b")
            return ModelReply(content="descartado")
        return ModelReply(content="correcto")
    loop=AgentLoop(default_registry(),chat,ToolContext(workspace=Workspace(tmp_path)),mailbox=mb)
    res=asyncio.run(loop.run([dict(role="user",content="diseña")]))
    assert res.text=="correcto"
    assert [m["content"].split()[-1] for m in calls[-1][-2:]]==["azul","breve"]
    assert [e["ids"] for e in loop.events if e["type"]=="context_received"]==[["a","b"]]


def test_clarify(monkeypatch):
    from app.routes import agent
    from fastapi import HTTPException
    job=Job("testclarify5",meta={"conv":"test","incognito":True})
    monkeypatch.setattr(agent,"_jobs",lambda req:{"testclarify5":job})
    body={"id":"abc","conv":"other","text":"cambio"}
    async def data():return body
    def post():return asyncio.run(agent.clarify_job(job.id,NS(json=data)))
    with pytest.raises(HTTPException):post()
    body["conv"]="test"
    assert json.loads(post().body)["status"]=="queued"
    job.status="done"
    with pytest.raises(HTTPException):post()


def test_memory():
    b=dict(kv=NS(bytes_per_token=65536),peso_gib=5,max_ctx=8192,cabe_ctx=8192)
    assert fits(b,8192,10,9)
    assert not any([fits(b,8192,6,9),fits(b,8192,10,4),fits(b,16384,100,100),fits({},1024,30,30)])


def test_select():
    tools=[{"function":{"name":n}} for n in ("create_document","write_file","web_search","use_skill")]
    assert "create_document" in nombradas(tools,"Crea un archivo PDF")
    assert not nombradas(tools,"¿Qué es un PDF?")
    assert nombradas(tools,"busca en internet") == {"web_search"}
    assert nombradas(tools,"usa una skill") == {"use_skill"}


def test_packs():
    config=Path(__file__).resolve().parents[1]/"config"
    reg=SkillRegistry(config/"skills")
    reg.reload()
    assert all(len(list(p.parent.iterdir()))>1 for p in config.rglob("SKILL.md"))
    sk=reg.skills["resumen-de-documento"]
    assert "references/criterio.md" in reg.body_for(sk)[0]
    for p in config.rglob("assets/casos.json"):
        if (p.parents[1]/"references/criterio.md").exists():
            assert {x["invoke"] for x in json.loads(p.read_text())}=={True,False},p


def test_promote_once(tmp_path):
    switches=[]
    async def chat(messages,opts):
        return ModelReply(content="",tool_calls=[dict(name="list_files",arguments={"path":"."})])
    async def next_chat(messages,opts):
        assert len(messages)>1
        return ModelReply(content="listo")
    async def promote(messages):
        switches.append(True)
        loop._chat_raw=next_chat
        return True
    loop=AgentLoop(default_registry(),chat,ToolContext(workspace=Workspace(tmp_path)),max_rounds=2)
    loop.step_promote=promote
    r=asyncio.run(loop.run([dict(role="user",content="lista")]))
    assert switches==[True] and r.text=="listo" and loop.max_rounds==5


def test_late_note_without_repeating_tool(tmp_path):
    mb=Mailbox("late")
    seen=[]
    async def chat(messages,opts):
        seen.append(list(messages))
        if len(seen)==1:
            return ModelReply(content="",tool_calls=[dict(name="list_files",arguments={"path":"."})])
        if len(seen)==2:
            mb.post("add_context","azul")
        return ModelReply(content="azul" if len(seen)==3 else "gris")
    loop=AgentLoop(default_registry(),chat,ToolContext(workspace=Workspace(tmp_path)),mailbox=mb,max_rounds=2)
    loop.allow_final_edit=True
    r=asyncio.run(loop.run([dict(role="user",content="lista")]))
    assert r.text=="azul" and len(seen)==3
    assert any("azul" in m.get("content","") for m in seen[-1])


def test_short_note_is_not_a_document():
    config=Path(__file__).resolve().parents[1]/"config"
    reg=SkillRegistry(config/"skills")
    reg.set_extra_dirs([(config/"plugins/documentos/skills","documentos")])
    ids=[s.id for s in reg.match("Redacta una nota de tres frases sobre el mar y el viento para una clase.",k=3)]
    assert "documento-word" not in ids
    assert reg.resolve("/documento-word Escribe una nota")[0].id=="documento-word"


def test_weak_semantic_route(tmp_path,monkeypatch):
    from app.capabilities import agent_hook as hook
    from app.capabilities.decision import CapabilityDecision
    config=Path(__file__).resolve().parents[1]/"config"
    reg=SkillRegistry(config/"skills")
    reg.reload()
    async def decide(*args,**kw):
        return CapabilityDecision(request_id="note",outcome="ROUTE",capability_id="skill:redaccion-de-correo",confidence=.31)
    hub=NS(sync_registry=lambda **kw:None,decide=decide,record=lambda *a,**kw:None)
    monkeypatch.setattr(hook,"hub_for",lambda *a:hub)
    monkeypatch.setattr(hook,"enabled",lambda:True)
    req=NS(app=NS(state=NS()))
    def choose(text):
        return asyncio.run(hook.plan_turn(req,"", [dict(role="user",content=text)],{},tmp_path,sk_reg=reg))
    assert choose("Redacta una nota de tres frases sobre el mar y el viento para una clase.").outcome=="NINGUNA"
    assert choose("Redacta un correo formal con asunto para un cliente").outcome=="ROUTE"
