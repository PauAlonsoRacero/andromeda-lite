import asyncio

from app.core import project_store, projects, storage_report
from app.routes.projects import open_project_folder


def test_project_archive_and_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(project_store, "_data_dir", lambda: tmp_path)
    opened = []
    monkeypatch.setattr(storage_report, "open_in_file_manager", lambda path: opened.append(path) or True)
    pid = "test-rc15"
    project = project_store.create({"id": pid, "name": "Árbol", "preferences": {"color": "a"}})
    for value in (True, False):
        prefs = {**project["preferences"], "archived": value}
        project = project_store.update(pid, {"preferences": prefs}, project["revision"])
        assert project_store.get(pid)["preferences"] == {"color": "a", "archived": value}
    assert asyncio.run(open_project_folder(pid)).status_code == 404
    folder = projects.project_root(pid, create=True)
    assert asyncio.run(open_project_folder(pid)).status_code == 200
    assert opened == [folder]
    folder.rename(tmp_path / "moved")
    folder.symlink_to(tmp_path / "moved")
    assert asyncio.run(open_project_folder(pid)).status_code == 404
    assert opened == [folder]
