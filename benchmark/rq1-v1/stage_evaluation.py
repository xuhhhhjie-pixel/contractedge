#!/usr/bin/env python3
"""Stage data in a NEW, disconnected checkout or copy one case's evaluation inputs.

Takes an independently obtained, pinned evaluator supplement. Does not download
or execute evaluator assets. Requires Python 3.10+ and an unprivileged account.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import audit_release as audit
from ce_rq1 import require


def copy_file(source, dest, expected):
    require(source.is_file() and not source.is_symlink(), 'Missing or linked source')
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    h = hashlib.sha256()
    with source.open('rb') as src, dest.open('xb') as out:
        for block in iter(lambda: src.read(1024 * 1024), b''):
            h.update(block)
            out.write(block)
    require(h.hexdigest() == expected, 'Source bytes differ from the pinned version')
    dest.chmod(0o400)


def git(root, *args):
    return subprocess.check_output(
        ['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.autocrlf=false', '-C', str(root), *args],
        text=True, env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')}).strip()


def checkout(source, dest, supplement, rows, meta):
    require((source / '.git').exists() and git(source, 'rev-parse', 'HEAD') == meta['tools_commit']
            and git(source, 'rev-parse', 'HEAD^{tree}') == meta['tools_tree'],
            'Use the pinned tools checkout')
    git(source.parent, 'clone', '--no-local', '--quiet', '--no-tags', '--single-branch',
        str(source), str(dest))
    git(dest, 'remote', 'remove', 'origin')
    require(not git(dest, 'remote') and not git(dest, 'status', '--porcelain')
            and git(dest, 'rev-parse', 'HEAD') == meta['tools_commit'], 'Wrong base checkout')
    for name, pin in meta['base_registry_sha256'].items():
        audit.checked(dest, 'system/release/' + name, pin)
    for name, pin in meta['administrative_files'].items():
        path = audit.file_at(dest, name)
        if path.exists():
            require(path.is_file() and path.stat().st_nlink == 1, 'Unexpected checkout member')
            path.unlink()
        copy_file(audit.file_at(supplement, 'metadata/' + name), path, pin)
    audit.verify_deployment(dest, rows, meta)
    git(dest, 'add', '--', *sorted(meta['administrative_files']))
    require(git(dest, 'write-tree') == meta['administrative_tree'], 'Different administrative tree')
    # Record a reproducible local artifact. It is not a public branch or authorization.
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    for role in ('AUTHOR', 'COMMITTER'):
        env['GIT_' + role + '_NAME'] = 'ContractEdge dataset assembly'
        env['GIT_' + role + '_EMAIL'] = 'dataset-build@localhost.invalid'
        env['GIT_' + role + '_DATE'] = '2027-01-01T06:25:00Z'
    subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgSign=false',
                    '-C', str(dest), 'commit', '-q', '-m',
                    'Bind reviewed RQ1 data in a separate administrator deployment'], check=True, env=env)
    require(not git(dest, 'status', '--porcelain') and not git(dest, 'remote')
            and git(dest, 'rev-parse', 'HEAD^{tree}') == meta['administrative_tree'],
            'Changed administrative checkout')


def stage_case(deployment, dest, supplement, rows, meta, case, evaluation):
    audit.verify_deployment(deployment, rows, meta)
    matches = [row for row in rows if row['case_id'] == case]
    require(len(matches) == 1, 'Select one case in this release')
    row, = matches
    require(row['action'] in {'regenerate_and_score', 'rescore_sealed'},
            'Only the 15 amended score packages require an overlay')
    idx = json.loads(audit.checked(supplement, 'supplement/review-index.json',
                                   meta['restricted_sha256']['supplement/review-index.json']))
    entry, = [item for item in idx['records'] if item['case'] == case]
    require(audit.canonical(entry['registration']) == row['registration_sha256'], 'Unexpected registry')
    changes = {item['path']: item['after'] for item in entry['changes']}
    files = entry['registration']['score_admin_lock']['evaluation']
    require(changes.keys() <= files.keys() and all(files[p] == v for p, v in changes.items()),
            'Changes outside the registered case')
    dest.mkdir(mode=0o700)
    for name, pin in files.items():
        source = (audit.file_at(supplement, 'supplement/objects/' + pin) if name in changes
                  else audit.file_at(evaluation, name))
        copy_file(source, audit.file_at(dest, name), pin)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--supplement', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    system = sub.add_parser('checkout')
    system.add_argument('--source', required=True, type=Path)
    case = sub.add_parser('case')
    case.add_argument('--deployment', required=True, type=Path)
    case.add_argument('--case', required=True)
    case.add_argument('--evaluation', type=Path, required=True)
    args = parser.parse_args()
    require(os.geteuid() != 0, 'Use an unprivileged account')
    meta, rows, _ = audit.public_audit()
    audit.verify_supplement(args.supplement, rows, meta)
    roots = [args.supplement] + ([args.source] if args.command == 'checkout'
                                 else [args.deployment, args.evaluation])
    out = args.output.absolute()
    require(not out.is_symlink() and not out.exists() and out.parent.is_dir(), 'Use a fresh output')
    require(all(p.is_dir() and not p.is_symlink() and not out.resolve().is_relative_to(p.resolve())
                for p in roots), 'Keep output separate from all inputs')
    with tempfile.TemporaryDirectory(prefix='.rq1-', dir=out.parent) as tmp:
        dest = Path(tmp) / 'data'
        if args.command == 'checkout':
            checkout(args.source.resolve(), dest, args.supplement, rows, meta)
        else:
            stage_case(args.deployment, dest, args.supplement, rows, meta, args.case, args.evaluation)
        require(not out.is_symlink() and not out.exists(), 'Output appeared during staging')
        dest.rename(out)
    print(json.dumps(dict(staged=args.command, tag=meta['tag'], score_calls=0, model_requests=0)))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f'stage_evaluation: {exc}')
