from datetime import datetime

import pytest

from app.core import projects, schedules
from app.routes.projects import _rules_review


def test_monthly_skip_short_month():
    task = schedules.validate(dict(title="Review", prompt="Review", kind="monthly", at="08:30", days=[31]))
    assert schedules.next_run(task, datetime(2026, 1, 31, 16)) == datetime(2026, 3, 31, 8, 30)
    for days in [[], [0], [32], [True], [2, 4]]:
        with pytest.raises(schedules.ScheduleError):
            schedules.validate(dict(title="Review", prompt="Review", kind="monthly", at="08:30", days=days))


def test_external_rule_change_invalidates_review(monkeypatch, tmp_path):
    monkeypatch.setattr(projects, "_data_dir", lambda: tmp_path)
    projects.save_file("project16", "AGENTS.md", b"before")
    first = _rules_review("project16", "AGENTS.md", b"after")
    assert "-before" in first["diff"] and "+after" in first["diff"]
    projects.save_file("project16", "AGENTS.md", b"other")
    assert first["fingerprint"] != _rules_review("project16", "AGENTS.md", b"after")["fingerprint"]
