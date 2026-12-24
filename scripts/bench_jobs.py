"""Coste local del diario de tareas sin inferencia."""
import asyncio
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.agent.jobs import JobManager,JobJournal


class Journal(JobJournal):
    writes=0
    def write(self,items):
        self.writes+=1
        super().write(items)


async def measure(path,count=500):
    journal=Journal(path)
    manager=JobManager(journal)
    async def finish(job):
        return SimpleNamespace(text="ok",rounds=1,hit_limit=False,cancelled=False)
    times=[]
    for i in range(count):
        start=time.perf_counter()
        job=manager.start(finish)
        job.meta={"task":f"tarea {i}"}
        manager.save(job)
        await job.task
        times.append((time.perf_counter()-start)*1000)
    assert len(journal.load())==min(count,journal.MAX)
    return dict(jobs=count,retained=len(manager._past),writes=journal.writes,median_ms=round(statistics.median(times),3),p95_ms=round(sorted(times)[int(.95*count)-1],3))


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(asyncio.run(measure(Path(tmp)/"jobs.json"))))
