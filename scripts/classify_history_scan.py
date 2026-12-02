"""Accept only reviewed non-secret coordinates in exact exported history bytes."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


def classify(rows, root, reviewed):
    expected = {}
    for row in reviewed:
        key = (row['file'], row['rule'], row['start'], row['end'])
        expected.setdefault(key, set()).add(row['sha256'])

    export_path = Path(os.path.abspath(root))
    root = export_path.resolve()
    failures = []
    for row in rows:
        path = Path(os.path.abspath(row['File']))
        if path.parent not in (export_path, root):
            raise ValueError('Scanner path is outside exported objects')
        key = (path.name, row['RuleID'], row['StartLine'], row['EndLine'])
        if key in expected:
            fd = os.open(root / path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError('Expected a regular exported object')
                with os.fdopen(fd, 'rb', closefd=False) as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() in expected[key]:
                        continue
            finally:
                os.close(fd)
        failures.append({'file': path.name, 'rule': row['RuleID'], 'line': row['StartLine']})
    return failures


if __name__ == '__main__':
    ledger = Path(__file__).resolve().parents[1] / '.github/workflows/history-scan-review.json'
    rows = json.load(sys.stdin)
    reviewed = json.loads(ledger.read_text())
    failures = classify(rows, Path(sys.argv[1]), reviewed)
    print(json.dumps({'reviewed_non_secret_matches': len(rows) - len(failures), 'unexpected': failures}))
    raise SystemExit(bool(failures))
