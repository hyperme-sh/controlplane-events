"""Accept only the official Python public signing fingerprint in image metadata."""
import json
from pathlib import Path
import sys

FINGERPRINT = '7169605F62C751356D054A26A821E680E5FA6305'

def known(finding, layers):
    return (Path(finding['File']).resolve() == (layers / 'image-config.json').resolve()
            and finding['RuleID'] == 'generic-api-key'
            and finding.get('Secret') == FINGERPRINT)

if __name__ == '__main__':
    rows = json.load(sys.stdin)
    layers = Path(sys.argv[1])
    unexpected = [r for r in rows if not known(r, layers)]
    fingerprint_count = len(rows) - len(unexpected)
    accepted = 0
    print(json.dumps({'public_source_matches': accepted,
                     'public_fingerprint_matches': fingerprint_count, 'unexpected': len(unexpected)}))
    for row in unexpected:
        print({k: row.get(k) for k in ('File', 'StartLine', 'RuleID')})
    raise SystemExit(bool(unexpected))
