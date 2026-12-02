import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import zipfile
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('model_export', SCRIPTS / 'export_release_contract.py')
exporter = importlib.util.module_from_spec(spec);spec.loader.exec_module(exporter)


@pytest.fixture(autouse=True)
def artifact_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path.resolve())


def wheel(tmp_path, version='0.2.0', change=None):
    files = {'controlplane_events/__init__.py': b'__all__ = ["Model"]\n', 'controlplane_events/model.py': b'class Model: pass\n',
             f'controlplane_events-{version}.dist-info/METADATA': f'Name: controlplane-events\nVersion: {version}\n'.encode()}
    if change: change(files)
    path = tmp_path/'test.whl'
    with zipfile.ZipFile(path,'w') as z:
        for name,data in files.items():z.writestr(name,data)
    return path


def test_metadata_change_preserves_complete_runtime_contract(tmp_path):
    a,_ = exporter.snapshot(wheel(tmp_path));b,e = exporter.snapshot(wheel(tmp_path,'0.24.0'))
    assert a == b
    assert e['version'] == '0.24.0'
    assert e['wheel_sha256'] == hashlib.sha256((tmp_path/'test.whl').read_bytes()).hexdigest()
    assert json.loads(a)['public_root_exports'] == ['Model']


def test_runtime_change_is_detected_without_execution(tmp_path):
    first,_=exporter.snapshot(wheel(tmp_path))
    def change(f):f['controlplane_events/model.py']=b'raise RuntimeError("do not import")\n'
    second,_=exporter.snapshot(wheel(tmp_path,change=change))
    assert first != second


@pytest.mark.parametrize('change',[
    lambda f:f.pop('controlplane_events/__init__.py'),
    lambda f:f.update({'other.py':b'unknown surface'}),
    lambda f:f.update({'controlplane_events/../escape.py':b'escape'}),
    lambda f:f.update({'controlplane_events/__init__.py':b'__all__ = compute_exports()'}),
    lambda f:f.update({'controlplane_events-0.2.0.dist-info/METADATA':b'Name: other\nVersion: 0.2.0\n'}),
])
def test_invalid_inventory_or_identity_rejected(tmp_path,change):
    with pytest.raises(ValueError):exporter.snapshot(wheel(tmp_path,change=change))


def test_bundled_schema_changes_are_part_of_contract(tmp_path):
    def schema(files):
        files['controlplane_events/schemas/event.json'] = b'{"type":"object"}'
    first, _ = exporter.snapshot(wheel(tmp_path, change=schema))
    def changed(files):
        files['controlplane_events/schemas/event.json'] = b'{"type":"string"}'
    second, _ = exporter.snapshot(wheel(tmp_path, change=changed))
    assert first != second


def test_wheel_input_requires_a_regular_file(tmp_path):
    link = tmp_path / 'selected.whl'
    link.symlink_to(wheel(tmp_path))
    with pytest.raises(ValueError, match='without directory or file links'):
        exporter.snapshot(link)
