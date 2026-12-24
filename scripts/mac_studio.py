"""Prueba de arranque en el motor nativo del Mac con perfil temporal."""
import json
from pathlib import Path
import sys
import tempfile
import time

import webview

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/e2e"))
from harness import stack


def main():
    report = {}
    with tempfile.TemporaryDirectory() as tmp, stack(Path(tmp)) as (port, _):
        win = webview.create_window("Andromeda · prueba", f"http://127.0.0.1:{port}/",
                                    width=1280, height=800, hidden=True)

        def check():
            def wait(expr):
                for _ in range(100):
                    if win.run_js(expr):
                        return
                    time.sleep(.15)
                raise RuntimeError(expr)
            try:
                wait("!!document.querySelector('textarea[data-composer]')")
                report["engine"] = win.run_js("navigator.userAgent")
                win.run_js("window.dispatchEvent(new CustomEvent('andromeda:open-settings',{detail:'general'}))")
                wait("document.querySelectorAll('.settings19 .cfg-item').length===16")
                win.run_js("document.querySelector('.cfg-item[data-section=models]').click()")
                wait("!!document.querySelector('.cfg-item.on[data-section=models]')")
                report["settings"] = True
                win.run_js("document.querySelector('.cfg-close').click()")
                wait("!document.querySelector('.settings19')")
                win.run_js("document.querySelectorAll('.sb-mode button')[1].click()")
                wait("!!document.querySelector('.studio19 .code-start')")
                report["code"] = True
            except Exception as exc:
                report["error"] = str(exc)[:300]
            finally:
                print(json.dumps(report), flush=True)
                win.destroy()

        webview.start(check, private_mode=True)
    return int(not report.get("code"))


if __name__ == "__main__":
    sys.exit(main())
