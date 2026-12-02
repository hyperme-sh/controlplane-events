"""Inspect every retained layer without executing it."""
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile

from container_audit import open_regular_artifact, regular_tar_member, workspace_artifact_path

def unpack_image(archive, destination, *, enforce_user=True):
    destination = Path(workspace_artifact_path(destination))
    # Inspect every final-image layer, including deleted lower-layer files.
    with open_regular_artifact(archive) as source, tarfile.open(fileobj=source) as outer:
        with regular_tar_member(outer, 'manifest.json') as member:
            manifest = json.load(member)
        if len(manifest)!=1:raise ValueError('Expected one saved image')
        with regular_tar_member(outer, manifest[0]['Config']) as member:
            config = json.load(member)
        if enforce_user and config.get('config',{}).get('User')!='65532:65532':raise ValueError('Runtime must be unprivileged')
        configured_names = []
        for variable in config.get('config', {}).get('Env', []):
            key = variable.partition('=')[0]
            if key.startswith(('HYPERMESH_', 'CONDUCTOR_')):
                configured_names.append(key)
                if enforce_user:
                    raise ValueError('Image must not inherit routing or credential configuration')
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        for i,name in enumerate(manifest[0]['Layers']):
            target=destination/str(i);target.mkdir(parents=True)
            with regular_tar_member(outer, name) as member_file, tarfile.open(fileobj=member_file) as layer:
                members=[]
                for member in layer:
                    path=PurePosixPath(member.name)
                    if path.is_absolute() or '..' in path.parts:raise ValueError('Unsafe layer path')
                    # No links/devices are materialized; scan regular bytes in every layer.
                    if member.isfile() or member.isdir():members.append(member)
                layer.extractall(target,members=members,filter='data')
        (destination/"image-config.json").write_text(json.dumps(config,indent=2))
        return {"layers":len(manifest[0]["Layers"]),"user":config.get("config",{}).get("User", ""), "configured_environment_names": sorted(set(configured_names))}



if __name__ == '__main__':
    print(json.dumps(unpack_image(sys.argv[1], Path(sys.argv[2]))))
