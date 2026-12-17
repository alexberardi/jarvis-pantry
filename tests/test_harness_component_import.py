"""A package's commands are all command.py: each is imported as itself, not as the first one again."""
from app.services import test_harness


def test_each_command_py_is_its_own_module(tmp_path, monkeypatch):
    for name in ("add_event", "get_calendar_events"):
        (tmp_path / "commands" / name).mkdir(parents=True)
        (tmp_path / "commands" / name / "command.py").write_text(f"NAME = {name!r}\n")
    monkeypatch.setattr(test_harness, "_REPO_DIR", str(tmp_path))
    monkeypatch.setattr("sys.path", list(__import__("sys").path))
    monkeypatch.delitem(__import__("sys").modules, "command", raising=False)

    first = test_harness._import_component("commands/add_event/command.py")
    second = test_harness._import_component("commands/get_calendar_events/command.py")
    again = test_harness._import_component("commands/add_event/command.py")

    assert (first.NAME, second.NAME, again.NAME) == ("add_event", "get_calendar_events", "add_event")
