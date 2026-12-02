import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tarfile

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import container_audit

spec = importlib.util.spec_from_file_location('inspect_container', SCRIPTS / 'inspect-container.py')
inspector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inspector)


def add_file(archive, name, data):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    archive.addfile(member, io.BytesIO(data))


@pytest.fixture
def saved_image(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path.resolve())
    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode='w') as archive:
        add_file(archive, 'app/example.txt', b'data')
    path = tmp_path / 'image.tar'
    with tarfile.open(path, mode='w') as archive:
        manifest = [{'Config': 'config.json', 'Layers': ['layer.tar']}]
        add_file(archive, 'manifest.json', json.dumps(manifest).encode())
        add_file(archive, 'config.json', b'{"config":{"User":"65532:65532"}}')
        add_file(archive, 'layer.tar', layer.getvalue())
    return path


@pytest.mark.parametrize('audit', [container_audit.layers, inspector.unpack_image])
def test_saved_image_audit_creates_a_private_fresh_output(saved_image, audit):
    output = saved_image.with_name('layers')
    assert audit(saved_image, output)['layers'] == 1
    assert (output / '0/app/example.txt').read_bytes() == b'data'
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    with pytest.raises(FileExistsError):
        audit(saved_image, output)


def test_source_bundle_check_accepts_regular_saved_image(saved_image):
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'assert-no-source-bundles.py'), str(saved_image)],
        capture_output=True, text=True, check=True,
    )
    assert 'No source bundles in any of the 1 image layers' in result.stdout


def test_image_audit_refuses_a_linked_archive(saved_image):
    link = saved_image.with_name('linked.tar')
    link.symlink_to(saved_image)
    output = saved_image.with_name('layers')
    with pytest.raises(ValueError, match='without directory or file links'):
        container_audit.layers(link, output)
    assert not output.exists()


def test_image_audit_refuses_inputs_and_outputs_outside_its_workspace(saved_image, monkeypatch):
    workspace = saved_image.with_name('workspace')
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    with pytest.raises(ValueError, match='leaves the working directory'):
        container_audit.layers(saved_image, workspace / 'layers')
    with pytest.raises(ValueError, match='leaves the working directory'):
        container_audit.layers(workspace / 'image.tar', saved_image.with_name('layers'))
