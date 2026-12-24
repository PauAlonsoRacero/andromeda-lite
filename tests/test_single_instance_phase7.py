import subprocess
import sys

import pytest

from app.core.single_instance import AlreadyRunning, InstanceLock


def test_second_acquire_fails_until_released(tmp_path):
    p = tmp_path / "a.lock"
    a = InstanceLock(p).acquire()
    with pytest.raises(AlreadyRunning):
        InstanceLock(p).acquire()
    a.release()
    InstanceLock(p).acquire().release()


def test_lock_is_freed_when_process_dies(tmp_path):
    p = tmp_path / "b.lock"
    code = f"import sys;sys.path.insert(0,{str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'backend')!r});" \
           f"from app.core.single_instance import InstanceLock;InstanceLock({str(p)!r}).acquire();import os;os._exit(0)"
    subprocess.run([sys.executable, "-c", code], check=True)
    InstanceLock(p).acquire().release()                     # el proceso murió sin liberar: el SO soltó el bloqueo


def test_other_process_cannot_take_it(tmp_path):
    p = tmp_path / "c.lock"
    with InstanceLock(p):
        code = f"import sys;sys.path.insert(0,{str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'backend')!r});" \
               f"from app.core.single_instance import InstanceLock,AlreadyRunning\ntry:\n InstanceLock({str(p)!r}).acquire();sys.exit(0)\nexcept AlreadyRunning:\n sys.exit(7)"
        assert subprocess.run([sys.executable, "-c", code]).returncode == 7
