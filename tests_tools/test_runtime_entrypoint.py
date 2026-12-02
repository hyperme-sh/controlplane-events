import importlib.util
import json
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("events_entrypoint", ROOT / "selfhost/entrypoint.py")
entrypoint = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(entrypoint)


def test_runtime_uses_image_interpreter_for_the_checked_in_default_command():
    dockerfile = (ROOT / "Dockerfile").read_text()
    command = json.loads(next(line.split(" ", 1)[1] for line in dockerfile.splitlines() if line.startswith("CMD ")))
    expected = [sys.executable, "-I", *command[1:]]
    assert entrypoint.launch_arguments(command) == expected
    assert entrypoint.launch_arguments(["python", *command[1:]]) == expected
    assert entrypoint.launch_arguments([sys.executable, "-I", *command[1:]]) == expected


@pytest.mark.parametrize("module", ["controlplane_events.migrate", "controlplane_events.test_cleanup"])
def test_runtime_preserves_owner_maintenance_arguments(module):
    args = ["-m", module, "--database-url-file", "/run/secrets/owner-db"]
    assert entrypoint.launch_arguments(["python", *args]) == [sys.executable, "-I", *args]


@pytest.mark.parametrize("args", [
    ["another-program"],
    ["python", "-m", "other_module"],
    ["python", *entrypoint.INBOX_ARGS, "0"],
    ["python", *entrypoint.INBOX_ARGS, "8000", "--reload"],
])
def test_runtime_refuses_other_commands_before_reading_configuration(monkeypatch, args):
    def unexpected_verification(_):
        pytest.fail("An unsupported command must not reach database verification")

    monkeypatch.setattr(entrypoint, "verify", unexpected_verification)
    monkeypatch.setattr(sys, "argv", ["entrypoint.py", *args])
    with pytest.raises(ValueError, match="Events"):
        entrypoint.main()
