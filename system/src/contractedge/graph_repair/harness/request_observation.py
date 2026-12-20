"""Research-only, candidate-bound observations after a successful published build."""
import json
from hashlib import sha256
import os
from pathlib import Path
import time

from contractedge.dataset.benchmark import file_sha
from contractedge.execution import probes, request_delta as delta
from contractedge.experiments import m1
from contractedge.graph_repair.state import write_json
from contractedge.source.snapshot import compute_snapshot

OPTION = delta.OPTION
MAX_ATTEMPTS = 2
RUN_SECONDS = 480
RESERVE_SECONDS = 60
MIN_RESPONSES = 2


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


def validate(profile):
    if delta.OPTION not in profile:
        return
    case = profile.get('case', {})
    route = profile.get('shared_public', {})
    adapter = delta.ADAPTERS.get(case.get('id'))
    if (adapter is None or profile[delta.OPTION] != delta.VERSION
            or profile.get('research_public_feedback') != 'public-feedback-v3'
            or not profile.get('research_fusion') or not profile.get('round_unit')
            or profile.get('fusion_pair', {}).get('arm') != 'RESEARCH'
            or profile.get('research', {}).get('m4') != {'kind': 'unregistered'}
            or any(key in profile for key in ('post_edit_public_pair', 'post_edit_public_validation',
                                                'public_product_check', 'public_dependency_locator'))
            or case.get('source_sha256') != adapter.SOURCE
            or case.get('task_manifest_sha256') != adapter.MANIFEST
            or route != {'kind': 'published-build', 'scenario': adapter.SCENARIO,
                         'environment_sha256': adapter.ENVIRONMENT}
            or profile['tools']['public_seconds'] != adapter.SECONDS):
        raise ValueError('Unregistered research request observation')


def cited(adapter, handoff, task):
    if sha256(task.encode()).hexdigest() != adapter.REQUIREMENT:
        raise ValueError('Public task differs from the registered request contract')
    docs = {'task': {'text': task, 'first_line': 1}}
    return any(src.get('document') == 'task' and m1._quoted(src, docs)
               and any(word in src['quote'] for word in adapter.ANCHORS)
               for item in handoff.get('clear_requirements', []) if item.get('type') == 'change'
               for src in item.get('sources', []) if isinstance(src, dict))


def checked_results(adapter, report, directory, snapshot):
    """Verify closure and raw captured bytes before exposing any comparison."""
    path = directory/'report.json'
    if (path.is_symlink() or _canonical(json.loads(path.read_bytes())) != _canonical(report)
            or report.get('schema_version') != 'ce.method_behavior_probes.v1'
            or report['case_id'] != adapter.CASE or report['snapshot_id'] != snapshot
            or report['source_unchanged'] is not True
            or report['cleanup']['status'] != 'OWNED_CONTAINERS_CLOSED'
            or report['private_materials_loaded'] is not False
            or report['hidden_semantic_evaluation'] != 'NOT_RUN' or len(report['probes']) != 1):
        raise ValueError('Unbound or unclosed request observation')
    row = report['probes'][0]
    files = directory/adapter.IDENTITY
    if (row['probe_id'] != adapter.IDENTITY or row['scenario'] != adapter.SCENARIO
            or row['snapshot_id'] != snapshot or row['probe_sha256'] != adapter.PROGRAM_SHA
            or row['boundary'] != adapter.BOUNDARY or files.is_symlink()
            or any((files/name).is_symlink() for name in ('main.go', 'stdout'))
            or file_sha(files/'main.go') != adapter.PROGRAM_SHA):
        raise ValueError('Request identity mismatch')
    if report['status'] == 'PROBE_ERROR' and row['status'] == 'PROBE_ERROR':
        if row['checks']:
            raise ValueError('Incomplete request observation claims checks')
        return None
    if (report['status'] != 'COMPLETE' or row['status'] != 'COMPLETE'
            or type(row['returncode']) is not int or row['returncode'] != 0
            or row['timed_out'] is not False or row['output_limited'] is not False):
        raise ValueError('Invalid request observation status')
    observations = delta.from_stdout(adapter, (files/'stdout').read_text())
    statements = delta.specification(adapter)['checks']
    expected = [{**x, 'statement': statements[x['id']]} for x in observations]
    if _canonical(row['checks']) != _canonical(expected):
        raise ValueError('Request observation differs from captured fields')
    return observations


def project(adapter, checks):
    if checks is None:
        return {'status': 'UNOBSERVED', 'reason': 'NO_COMPLETE_CAPTURE'}
    failed = [x for x in checks if x['status'] == 'FAIL']
    result = {'status': 'MISMATCH' if failed else 'OBSERVED_MATCH',
              'scope': adapter.BOUNDARY, 'tested': [x['id'] for x in checks]}
    if failed:
        first = failed[0]
        old, new = adapter.MODES[first['id']]
        result.update(failed=[x['id'] for x in failed],
                      example={'mode': first['id'], 'current': old, 'desired': new,
                               'observed': first['observed'], 'expected': first['expected']})
    return result


class RequestObservation:
    """Single frozen matrix on the first eligible edit and at most one new snapshot."""

    def __init__(self, profile, handoff, requirement, out, model, workspace, tools):
        validate(profile)
        if profile.get(delta.OPTION) != delta.VERSION:
            raise ValueError('Missing explicit research request option')
        self.adapter = adapter = delta.ADAPTERS[profile['case']['id']]
        self.model = model
        self.workspace = Path(workspace)
        self.tools = Path(tools)
        self.directory = Path(out)/'request-observations'
        self.directory.mkdir()
        self.active = cited(adapter, handoff, requirement)
        self.started = set()
        self.public_seconds = profile['tools']['public_seconds']
        self.request_seconds = profile['model']['request_seconds']
        write_json(self.directory/'selection.json', {
            'version': delta.VERSION, 'case': adapter.CASE, 'task_manifest': adapter.MANIFEST,
            'program_sha256': adapter.PROGRAM_SHA, 'environment': adapter.ENVIRONMENT,
            'status': 'SELECTED' if self.active else 'MISSING_PUBLIC_CITATION',
            'max_runs': MAX_ATTEMPTS, 'timeout_seconds': RUN_SECONDS,
            'requirement_sha256': adapter.REQUIREMENT, 'public_inputs_only': True, 'hidden_semantic_evaluation': 'NOT_RUN'})

    def has_time(self, start):
        deadline = min(self.model.deadline - MIN_RESPONSES*self.request_seconds,
                       start + self.public_seconds)
        return deadline - time.monotonic() >= RUN_SECONDS + RESERVE_SECONDS

    def observe(self, record, snapshot, source, left):
        from contractedge.graph_repair.harness.common_checks import source_tree_sha
        adapter = self.adapter
        seq = record['sequence']
        destination = self.directory/str(seq)
        destination.mkdir()
        event = {'action': seq, 'snapshot': snapshot, 'source_sha256': source,
                 'version': delta.VERSION, 'case': adapter.CASE, 'program_sha256': adapter.PROGRAM_SHA,
                 'hidden_semantic_evaluation': 'NOT_RUN', 'started': False}

        def finish(result):
            write_json(destination/'receipt.json', {**event, 'observation': result})
            record['request_observation'] = {**event, 'sha256': file_sha(destination/'receipt.json')}
            return result

        # Preserve the existing public tool deadline, plus two possible responses
        # before the independent delivery reserve. No model budget is added.
        fs = os.statvfs(destination)
        reason = None
        if not self.active:
            reason = 'MISSING_PUBLIC_CITATION'
        elif snapshot in self.started or len(self.started) >= MAX_ATTEMPTS:
            reason = 'SNAPSHOT_ALREADY_ATTEMPTED' if snapshot in self.started else 'LIMIT'
        elif left < MIN_RESPONSES or not self.has_time(record['start_monotonic']):
            reason = 'INSUFFICIENT_BUDGET'
        elif fs.f_bavail * fs.f_frsize < 3 * 1024**3 or fs.f_favail < 60000:
            reason = 'INSUFFICIENT_SPACE'
        if reason:
            return finish({'status': 'NOT_RUN', 'reason': reason})

        root = Path(json.loads((self.workspace/'workspace.json').read_bytes())['source_root'])
        if (not root.resolve().is_relative_to(self.workspace.resolve())
                or compute_snapshot(root).snapshot_id != snapshot or source_tree_sha(root) != source):
            raise ValueError('Changed request observation candidate')
        # Re-evaluate slack after the source identity check. The original
        # model and action deadlines include all setup and teardown time.
        if not self.has_time(record['start_monotonic']):
            return finish({'status': 'NOT_RUN', 'reason': 'INSUFFICIENT_BUDGET'})
        self.started.add(snapshot)
        event['started'] = True
        write_json(destination/'intent.json', event)
        reports = destination/'evidence'
        report = probes.run_method_probes(
            self.workspace, reports, self.tools, [delta.specification(adapter)], timeout_seconds=RUN_SECONDS)
        checks = checked_results(adapter, report, reports, snapshot)
        if source_tree_sha(root) != source or compute_snapshot(root).snapshot_id != snapshot:
            raise ValueError('Candidate changed during request observation')
        event.update(report_sha256=file_sha(reports/'report.json'), seconds=report['elapsed_seconds'],
                     capture_sha256=file_sha(reports/adapter.IDENTITY/'stdout'))
        return finish(project(adapter, checks))
