"""Create a new unfunded RESEARCH selection. No operator, provider or scorer."""
import argparse
import hashlib
import json
from pathlib import Path

import research_selection
from contractedge.graph_repair.harness import investigation as inv


def derive(source, target, version):
    if version not in (inv.GUARD, inv.GUIDED):
        raise ValueError('Select an explicit v4 investigation variant')
    data = research_selection.read(source)
    research_selection.validate(data)
    if data[inv.FIELD] != inv.ADAPTIVE:
        raise ValueError('Expected an unchanged research v3 selection')
    changed = {**data, inv.FIELD: version}
    policies = research_selection.validate(changed)
    payload = (json.dumps(changed, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()
    with target.open('xb') as out:
        out.write(payload)
    return {'cases': len(policies), 'units': len(data['units']), 'changed': inv.FIELD,
            'before': inv.ADAPTIVE, 'after': version, 'selection_sha256': hashlib.sha256(payload).hexdigest(),
            'status': 'SELECTION_ONLY'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='actual original v3 research selection')
    parser.add_argument('target', type=Path, help='new file outside any frozen run')
    parser.add_argument('--version', required=True, choices=(inv.GUARD, inv.GUIDED))
    args = parser.parse_args()
    print(json.dumps(derive(args.source, args.target, args.version), sort_keys=True))


if __name__ == '__main__':
    main()
