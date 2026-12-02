import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest


spec = importlib.util.spec_from_file_location(
    'qualify_runtime', Path(__file__).resolve().parents[1] / 'selfhost/qualify-runtime.py',
)
qualify_runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualify_runtime)


@pytest.mark.parametrize('reference', [
    'events-runtime:preparation',
    'ghcr.io/hyperme-sh/controlplane-events/runtime:preparation-123-1',
    'localhost:5000/events-runtime:preparation',
    '[::1]:5000/events-runtime:preparation',
    'registry.example/events-runtime@sha256:' + 'a' * 64,
    'sha256:' + 'a' * 64,
])
def test_inspect_local_image_resolves_reference_to_id_and_metadata(monkeypatch, reference):
    image_id = 'sha256:' + 'a' * 64
    metadata = {'Id': image_id, 'Config': {'User': '65532:65532'}}
    call = Mock(return_value=json.dumps([metadata]))
    monkeypatch.setattr(qualify_runtime, 'call', call)

    assert qualify_runtime.inspect_local_image(reference) == (image_id, metadata)
    call.assert_called_once_with(['docker', 'image', 'inspect', '--', reference])


@pytest.mark.parametrize('reference', ['', '-invalid', 'events runtime', 'events\nruntime', '/events'])
def test_inspect_local_image_rejects_invalid_operand_before_docker(monkeypatch, reference):
    call = Mock()
    monkeypatch.setattr(qualify_runtime, 'call', call)

    with pytest.raises(ValueError, match='Docker image reference or ID'):
        qualify_runtime.inspect_local_image(reference)

    call.assert_not_called()


@pytest.mark.parametrize('images', [
    [],
    [{'Id': 'events-runtime:preparation'}],
    [{'Id': 'sha256:abc'}],
    [{'Id': None}],
])
def test_inspect_local_image_requires_a_full_id(monkeypatch, images):
    monkeypatch.setattr(qualify_runtime, 'call', Mock(return_value=json.dumps(images)))

    with pytest.raises(ValueError, match='local image'):
        qualify_runtime.inspect_local_image('events-runtime:preparation')


def test_owner_guard_probe_uses_supported_command_without_overriding_entrypoint(monkeypatch):
    run = Mock(return_value=CompletedProcess([], 0, '', ''))
    monkeypatch.setattr(qualify_runtime.subprocess, 'run', run)
    image_id = 'sha256:' + 'a' * 64

    qualify_runtime.check_owner_guard(image_id, 'internal', Path('fixture.env'), expect_refusal=False)

    command = run.call_args.args[0]
    assert '--entrypoint' not in command
    assert command[-6:] == [
        '--', image_id, '/app/.venv/bin/python', '-m', 'controlplane_events.migrate', '--help',
    ]


@pytest.mark.parametrize(('code', 'stderr', 'is_refusal'), [
    (1, qualify_runtime.OWNER_GUARD_REFUSAL + '\n', True),
    (125, 'Docker could not start the container', False),
    (1, 'Unrelated command failure', False),
    (0, '', False),
])
def test_owner_guard_probe_distinguishes_explicit_refusal(monkeypatch, code, stderr, is_refusal):
    run = Mock(return_value=CompletedProcess([], code, '', stderr))
    monkeypatch.setattr(qualify_runtime.subprocess, 'run', run)
    image_id = 'sha256:' + 'a' * 64
    if is_refusal:
        qualify_runtime.check_owner_guard(image_id, 'internal', Path('fixture.env'), expect_refusal=True)
    else:
        with pytest.raises(ValueError, match='explicit Events owner guard refusal'):
            qualify_runtime.check_owner_guard(image_id, 'internal', Path('fixture.env'), expect_refusal=True)
