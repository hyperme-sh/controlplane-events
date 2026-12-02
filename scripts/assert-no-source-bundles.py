"""Reject removed source-bundle directories in every newly built image layer."""
import json
from pathlib import PurePosixPath
import sys
import tarfile

from container_audit import open_regular_artifact, regular_tar_member

with open_regular_artifact(sys.argv[1]) as source, tarfile.open(fileobj=source) as image:
    with regular_tar_member(image, 'manifest.json') as member:
        manifests = json.load(member)
    if len(manifests) != 1:
        raise ValueError('Expected one qualified image')
    layers = manifests[0]['Layers']
    for name in layers:
        with regular_tar_member(image, name) as member_file, tarfile.open(fileobj=member_file) as layer:
            for member in layer:
                parts = PurePosixPath(member.name).parts
                if parts[:3] == ('usr', 'share', 'doc') and len(parts) >= 5:
                    if parts[4] in ('sources', 'debian-sources', 'base-sources'):
                        raise ValueError('Source bundle remains in image layer: ' + member.name)
print('No source bundles in any of the %d image layers' % len(layers))
