"""Pools privados de ejecución con cierre explícito y reapertura tras reiniciar."""

from concurrent.futures import Executor, ThreadPoolExecutor
from threading import Lock


class RuntimeExecutor(Executor):
    def __init__(self, *, workers: int, name: str):
        self._workers = workers
        self._name = name
        self._lock = Lock()
        self._pool: ThreadPoolExecutor | None = None

    def submit(self, fn, /, *args, **kwargs):
        with self._lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix=self._name)
            return self._pool.submit(fn, *args, **kwargs)

    def shutdown(self, wait=True, *, cancel_futures=False):
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=cancel_futures)
