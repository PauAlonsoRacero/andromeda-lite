"""Memoria temporal y latencia del cálculo de cambios de un editor."""
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.agent import isolated_ws


def measure(root,count=4800):
    for i in range(count):
        folder=root/str(i//100)
        folder.mkdir(exist_ok=True)
        (folder/f"{i}.py").write_bytes(b"x = 1\n"*256)
    iso=isolated_ws.make(root)
    try:
        (iso.root/"0/1.py").write_text("x = 2\n")
        times=[]
        for _ in range(7):
            start=time.perf_counter()
            result=iso.changes()
            times.append((time.perf_counter()-start)*1000)
            assert result==[dict(path="0/1.py",status="modified",conflict=False)]
        tracemalloc.start()
        iso.changes()
        peak=tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        return dict(files=count,median_ms=round(statistics.median(times),2),peak_bytes=peak)
    finally:
        iso.cleanup()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(measure(Path(tmp))))
