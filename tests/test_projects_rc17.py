from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core import project_store, schedules
from app.control_plane import coordinator
from app.routes.schedules import _check_project

TASK = dict(title="Review", prompt="Review", kind="daily", at="08:30")


def test_binding(tmp_path):
    db = tmp_path / "s.sqlite"
    store = schedules.ScheduleStore(db)
    now = datetime.now()
    task = store.create(dict(TASK, project_id="project17", require_team=True), now)
    store.update(task["id"], {"title": "New title"}, now)
    saved = schedules.ScheduleStore(db).get(task["id"])
    assert saved["project_id"] == "project17" and saved["require_team"] is True
    assert store.create(TASK, now)["project_id"] is None


@pytest.mark.parametrize("data", [{"project_id": "../path"}, {"require_team": True}, {"require_team": "false"}])
def test_bad_binding(data):
    with pytest.raises(schedules.ScheduleError):
        schedules.validate({**TASK, **data})


def test_guard(monkeypatch):
    task = dict(project_id="project17", require_team=True)
    monkeypatch.setattr(project_store, "get", lambda pid: {"id": pid})
    state = {"enabled": False}
    store = SimpleNamespace(project=lambda pid: state)
    monkeypatch.setattr(coordinator, "get_coordinator", lambda app: SimpleNamespace(store=store))
    with pytest.raises(schedules.ScheduleError):
        _check_project(None, task)
    state["enabled"] = True
    _check_project(None, task)
    monkeypatch.setattr(project_store, "get", lambda pid: None)
    with pytest.raises(schedules.ScheduleError):
        _check_project(None, task)
