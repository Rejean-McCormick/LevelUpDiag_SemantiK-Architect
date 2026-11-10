#!/usr/bin/env python3
"""Read-only check for the three independent Konstellation-Light reader schemas.

The identical copies in SA, Runtime Orchestrator and Spek are an observed
compatibility requirement for this exact snapshot; the check does not approve
publication, validate semantic data, or require all products to be co-deployed.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

FILES = ('contract.py', 'contract.schema.json')
BASE = Path('integrations/konstellation_light')


def check_repositories(roots: dict[str, Path]) -> dict:
    findings = {}
    for label, root in roots.items():
        values = {}
        for name in FILES:
            file = Path(root) / BASE / name
            if not file.is_file() or file.is_symlink():
                values[name] = None
            else:
                values[name] = hashlib.sha256(file.read_bytes()).hexdigest()
        findings[label] = values
    baseline = next(iter(findings.values()), {})
    complete = len(findings) == 3 and all(v and v == baseline.get(k) for row in findings.values() for k,v in row.items())
    return {
        'format':'levelupdiag.branch04-shared-reader-contract/1.0',
        'status':'MATCHED_SOURCE_BYTES' if complete else 'BLOCKED',
        'scope':'SA + Runtime Orchestrator + Spek local reader contract files only',
        'files': findings,
        'runtime_qualified':False,'publication_authorized':False,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('architect', 'orchestrator', 'spek'):
        parser.add_argument('--'+key, required=True, type=Path)
    args = parser.parse_args(argv)
    result = check_repositories({k:getattr(args,k) for k in ('architect','orchestrator','spek')})
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0 if result['status']=='MATCHED_SOURCE_BYTES' else 2

if __name__ == '__main__':
    raise SystemExit(main())
