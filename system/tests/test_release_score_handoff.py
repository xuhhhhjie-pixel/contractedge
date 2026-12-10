"""Run the released post-seal batch wrapper and real rootless permission probe."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from contractedge.graph_repair.harness import ordinary_batch
from tests.fixtures.score_handoff_fixture import LABELS, SOURCE_TEXT, supervise, start

from run_pair import SCORE_ADMIN, SCORE_LAUNCH, digest, load, register_score, score_sealed_slot, slot_args, verified_plan


pytestmark = pytest.mark.skipif(os.environ.get('CE_TEST_SCORE_HANDOFF') != '1',
                               reason='explicit rootless Docker score handoff acceptance')


def command(*argv):
    return [sys.executable, *map(str, argv)]


def run(root, label, argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=75)
    (root / f'{label}.stdout').write_text(result.stdout)
    (root / f'{label}.stderr').write_text(result.stderr)
    return result


def prepare(tmp_path, mode='pass'):
    root = tmp_path / 'fixture'
    batch, freeze, slot = start(root, mode)
    expected = 4 if mode == 'bad-supervision' else 0
    code = supervise(batch, mode)
    assert code == expected, (code, (batch/'live-supervision'/LABELS[0]/'controller.stderr').read_text())
    log = root / 'wrapper'
    log.mkdir(mode=0o700)
    return root, batch, freeze, slot, log


def bind(tmp_path, mode='pass'):
    root, batch, freeze, slot, log = prepare(tmp_path, mode)
    admin = run(root, 'score-preparation', command(SCORE_ADMIN, *slot_args(batch, digest(freeze), LABELS[0]),
                                                   '--qualification'))
    assert admin.returncode == 0, admin.stderr
    score_freeze = batch / 'pending-score-bindings' / LABELS[0] / 'FREEZE.json'
    emitted = json.loads(admin.stdout.splitlines()[-1])
    assert emitted['freeze_sha256'] == digest(score_freeze)
    approval = register_score(score_freeze, log/'approval-sidecar.json',
                              prepared_sha=emitted['freeze_sha256'], batch_freeze=digest(freeze),
                              slot=LABELS[0], case=slot, source=SOURCE_TEXT)
    return root, batch, freeze, Path(slot['score_out']), score_freeze, approval


def score_command(freeze, approval):
    return command(SCORE_LAUNCH, '--freeze', freeze, '--authorization', approval, '--qualification')


def first_output(slot):
    return Path(slot['score_out'])


def check_successor(freeze, *, allowed):
    slot = load(freeze)['slots'][LABELS[1]]['slot']
    profile = Path(slot['profile'])
    target = Path(slot['live_out'])
    if allowed:
        result = ordinary_batch.check(load(profile), profile, target)
        assert result['status'] == 'PASS' and result['sequence'] == 2
    else:
        with pytest.raises(ValueError, match='did not close cleanly'):
            ordinary_batch.check(load(profile), profile, target)
        result = {'status': 'PREDECESSOR_NOT_CLOSED'}
    (freeze.parent.parent / 'successor-gate.json').write_text(json.dumps(result, indent=2))
    assert not target.exists()


def test_synthetic_approval_and_claim_are_not_formal(tmp_path):
    root, batch, freeze, output, prepared, approval = bind(tmp_path)
    with pytest.raises(ValueError, match='cannot be interchanged'):
        verified_plan(batch, digest(freeze), LABELS[0])
    completed = run(root, 'formal-refused', score_command(prepared, approval)[:-1])
    assert completed.returncode != 0
    assert 'cannot be interchanged' in completed.stderr
    assert not output.exists()


@pytest.mark.parametrize('mode', ['pass', 'semantic-fail', 'permission-failure', 'failed-process',
                                  'missing-result', 'wrong-result', 'wrong-exit'])
def test_wrapper_scores_once_and_controls_successor(tmp_path, mode):
    root, batch, freeze, slot, log = prepare(tmp_path, mode)
    score = first_output(slot)
    success = mode in ('pass', 'semantic-fail')
    check_successor(freeze, allowed=False)
    if success:
        result = score_sealed_slot(batch, log, digest(freeze), LABELS[0], SOURCE_TEXT, qualification=True)
        assert result['qualification_only'] is True
        assert result['score']['status'] == ('PASS' if mode == 'pass' else 'SEMANTIC_FAIL')
    else:
        with pytest.raises(ValueError, match='recognized behavior result'):
            score_sealed_slot(batch, log, digest(freeze), LABELS[0], SOURCE_TEXT, qualification=True)
    result = load(score / 'RESULT.json')
    approval = batch/'pending-score-bindings'/LABELS[0]/'AUTHORIZATION.json'
    assert load(score/'CLAIM.json')['approval_sha256'] == digest(approval)
    sidecar = load(log/f'{LABELS[0]}.score-approval-receipt.json')
    assert sidecar['authorization'] == str(approval) and 'utc' in sidecar and 'utc' not in load(approval)
    assert (log / f'{LABELS[0]}.completion.json').exists() == success
    assert (score / 'independent-score/TEST_SCORER_ENTERED.json').exists() == (mode != 'permission-failure')
    observed = [json.loads(line) for line in (score/'preflight.stdout').read_text().splitlines()]
    assert [x['stage'] for x in observed] == ['A', 'B/C', 'container_access']
    probe = observed[-1]
    assert '--network=none' in probe['argv'] and ',readonly' in ' '.join(probe['argv'])
    if mode == 'permission-failure':
        assert result['status'] == 'PREFLIGHT_FAILED' and result['scorer_invocations'] == 0
        assert probe['exit_code'] == 1 and not (score/'INVOCATION.json').exists()
    else:
        assert probe['exit_code'] == 0 and result['scorer_invocations'] == 1
        assert (score / 'SCORER_STARTED.json').is_file()
        if not success:
            assert result['status'] == 'NOT_SCORED'
    check_successor(freeze, allowed=success)



def test_abstained_empty_patch_completes_seal_and_synthetic_scoring(tmp_path):
    _, batch, freeze, slot, log = prepare(tmp_path, 'empty-patch')
    live = Path(slot['live_out'])
    assert load(live/'fusion_m5_abstention.json') == {
        'status': 'ABSTAINED', 'execution': 'NOT_RUN', 'reason': 'NO_REGISTERED_PUBLIC_SCENARIO',
    }
    assert not (live/'candidate-checks/actions.jsonl').exists()
    assert load(live/'delivery.json')['status'] == 'EMPTY_PATCH'
    assert not first_output(slot).exists()
    check_successor(freeze, allowed=False)

    result = score_sealed_slot(batch, log, digest(freeze), LABELS[0], SOURCE_TEXT, qualification=True)
    assert result['qualification_only'] is True
    assert result['score']['status'] == 'PASS'
    assert load(first_output(slot)/'RESULT.json')['scorer_invocations'] == 1
    check_successor(freeze, allowed=True)


def test_disposable_workspace_artifacts_are_sealed_outside_the_scored_source(tmp_path):
    root, batch, freeze, slot, log = prepare(tmp_path, 'scratch-artifacts')
    live = Path(slot['live_out'])
    candidate = Path(load(live/'candidate/workspace.json')['source_root'])
    artifact = live/'delivery-scratch-artifacts'/'local-build-product'
    receipt = live/'delivery-scratch-artifacts.json'
    assert not (candidate/'local-build-product').exists()
    assert not (candidate/'empty-build-directory').exists()
    assert digest(artifact) == digest(Path(sys.executable))
    assert (artifact.parent/'empty-build-directory').is_dir()
    assert load(receipt)['state'] == 'QUARANTINED'
    assert load(live/'delivery.json')['quarantined_scratch']['sha256'] == digest(receipt)

    # Changing a tracked physical file still fails even with a valid quarantine receipt.
    tracked = candidate/'example.txt'
    contents = tracked.read_bytes()
    tracked.write_bytes(b'unsealed changes')
    refused = run(root, 'physical-mismatch', command(SCORE_ADMIN, *slot_args(batch, digest(freeze), LABELS[0]),
                                                     '--qualification'))
    assert refused.returncode and 'Physical and Git replay differ' in refused.stderr
    assert not (batch/'pending-score-bindings').exists()
    tracked.write_bytes(contents)

    def prepare_score(label):
        return run(root, label, command(SCORE_ADMIN, *slot_args(batch, digest(freeze), LABELS[0]),
                                        '--qualification'))

    body = receipt.read_bytes()
    receipt.write_bytes(body + b' ')
    refused = prepare_score('quarantine-mismatch')
    assert refused.returncode and 'Quarantined scratch receipt differs' in refused.stderr
    assert not (batch/'pending-score-bindings').exists()
    receipt.write_bytes(body)
    mode = artifact.stat().st_mode
    artifact.chmod(0o600)
    refused = prepare_score('quarantine-mode-mismatch')
    assert refused.returncode and 'Quarantined scratch evidence differs' in refused.stderr
    artifact.chmod(mode)
    assert not first_output(slot).exists()
    result = score_sealed_slot(batch, log, digest(freeze), LABELS[0], SOURCE_TEXT, qualification=True)
    assert result['score']['status'] == 'PASS'
    binding = load(batch/'pending-score-bindings'/LABELS[0]/'FREEZE.json')
    assert binding['files'][str(receipt)] == digest(receipt)
    check_successor(freeze, allowed=True)


def test_wrong_approvals_fail_before_claim(tmp_path):
    root, _, freeze, output, prepared, approval = bind(tmp_path)
    expected = load(approval)
    original = digest(approval)
    slot = load(freeze)['slots'][LABELS[0]]['slot']
    with pytest.raises(FileExistsError):
        register_score(prepared, root/'another-sidecar.json', prepared_sha=digest(prepared),
                       batch_freeze=digest(freeze), slot=LABELS[0], case=slot, source=SOURCE_TEXT)
    with pytest.raises(ValueError, match='differs from the preparation receipt'):
        register_score(prepared, root/'another-sidecar.json', prepared_sha='0'*64,
                       batch_freeze=digest(freeze), slot=LABELS[0], case=slot, source=SOURCE_TEXT)
    assert digest(approval) == original and not (root/'another-sidecar.json').exists()
    other = root / 'old-layout-score.json'
    other.write_bytes(approval.read_bytes())
    missing = approval.with_name('WITHHELD.test.json')
    approval.rename(missing)
    attempt = run(root, 'missing', score_command(prepared, approval))
    assert attempt.returncode and 'beside the score freeze' in attempt.stderr and not output.exists()
    missing.rename(approval)
    attempt = run(root, 'wrong-path', score_command(prepared, other))
    assert attempt.returncode and 'beside the score freeze' in attempt.stderr and not output.exists()
    for field, value in {'utc': 'unexpected', 'slot': LABELS[1], 'freeze_sha256': '0'*64,
                         'patch_sha256': '0'*64, 'max_calls': 2, 'run_id': 'wrong', 'source': ''}.items():
        approval.write_text(json.dumps({**expected, field: value}))
        attempt = run(root, f'wrong-{field}', score_command(prepared, approval))
        assert attempt.returncode and 'separate explicit approval' in attempt.stderr and not output.exists()
    approval.write_text(json.dumps(expected))
    check_successor(freeze, allowed=False)


def test_claim_is_exclusive_under_competition(tmp_path):
    root, _, freeze, output, prepared, approval = bind(tmp_path)
    argv = score_command(prepared, approval)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, root, f'competition-{n}', argv) for n in range(2)]
        results = [future.result() for future in futures]
    assert sorted(item.returncode for item in results) == [0, 1]
    receipt = digest(output/'RESULT.json')
    assert run(root, 'repeat', argv).returncode != 0
    assert digest(output/'RESULT.json') == receipt
    assert (output/'independent-score/TEST_SCORER_ENTERED.json').is_file()
    assert load(output/'RESULT.json')['scorer_invocations'] == 1
    check_successor(freeze, allowed=True)


@pytest.mark.parametrize('mode', ['interrupt-before', 'interrupt-after'])
def test_interrupted_claim_remains_locked(tmp_path, mode):
    root, _, freeze, output, prepared, approval = bind(tmp_path, mode)
    argv = score_command(prepared, approval)
    entered = output/'independent-score/TEST_SCORER_ENTERED.json'
    marker = output/'CLAIM.json' if mode == 'interrupt-before' else entered
    with (root/'interrupt.stdout').open('xb') as stdout, (root/'interrupt.stderr').open('xb') as stderr:
        process = subprocess.Popen(argv, stdout=stdout, stderr=stderr)
        try:
            deadline = time.monotonic() + 35
            while not marker.is_file() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.005)
            assert marker.is_file() and process.poll() is None
        finally:
            if process.poll() is None:
                process.kill()
            code = process.wait(timeout=10)
    if mode == 'interrupt-after':
        finish = output/'independent-score/score.json'
        deadline = time.monotonic() + 10
        while not finish.is_file() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert finish.is_file()
    assert code < 0 and not (output/'RESULT.json').exists()
    assert entered.exists() == (mode == 'interrupt-after')
    assert (output/'INVOCATION.json').exists() == (mode == 'interrupt-after')
    assert run(root, 'repeat-after-interrupt', argv).returncode != 0
    check_successor(freeze, allowed=False)


@pytest.mark.parametrize('mode', ['unsealed', 'bad-supervision'])
def test_wrapper_requires_genuine_live_closure(tmp_path, mode):
    _, batch, freeze, slot, log = prepare(tmp_path, mode)
    error = 'score-bind exited' if mode == 'unsealed' else 'controller exit is unconfirmed or abnormal'
    with pytest.raises(ValueError, match=error):
        score_sealed_slot(batch, log, digest(freeze), LABELS[0], SOURCE_TEXT, qualification=True)
    assert not first_output(slot).exists()
    check_successor(freeze, allowed=False)


def test_product_control_empty_patch_reaches_synthetic_scorer(tmp_path, monkeypatch, capsys):
    import score_admin
    from contractedge.execution import kubebuilder_product
    from contractedge.graph_repair.harness.common_checks import source_tree_sha

    root, batch, freeze, slot, log = prepare(tmp_path, 'empty-patch')
    live = Path(slot['live_out'])
    source = Path(load(live/'candidate/workspace.json')['source_root'])
    initial = source_tree_sha(source)
    assert load(live/'delivery.json')['status'] == 'EMPTY_PATCH'

    # Route only the real score admin's product gate through a synthetic CONTROL
    # view. The normal qualification freeze, permission checks and test adapter
    # continue to use the reserved synthetic case and its original score identity.
    monkeypatch.setattr(kubebuilder_product, 'CASE', slot['id'])
    route = {'kind': 'published-build', 'scenario': kubebuilder_product.SCENARIO,
             'environment_sha256': 'a' * 64}
    profile = {'case': {'id': slot['id']}, 'fusion_pair': {'arm': 'CONTROL'},
               'public_execution_feedback': 'public-execution-receipt-v1', 'research_fusion': {},
               'research': {'m4': {'kind': 'unregistered'}}, 'shared_public': route}
    identity = live/'identity.json'
    identity.write_text(json.dumps({**load(identity), 'profile': profile}) + '\n')
    abstention = live/'fusion_m5_abstention.json'
    abstention.write_text(json.dumps({**load(abstention), 'source_sha256': initial}) + '\n')
    journal = live/'candidate-checks'
    journal.mkdir()
    (journal/'registration.json').write_text(json.dumps({
        'kind': route['kind'], 'scenario': route['scenario'],
        'environment_sha256': route['environment_sha256'], 'initial_source_sha256': initial,
    }) + '\n')
    (journal/'actions.jsonl').write_text(''.join(json.dumps({
        'action': seq, 'source_sha256': initial, 'status': 'UNCHANGED',
    })+'\n' for seq in range(1, 9)))
    original_gate = ordinary_batch.require_post_edit_closure
    verified = []

    def verify_product_control(out, case):
        assert case == slot and out == live
        original_gate(out, {**case, 'arm': 'CONTROL', 'shared_public': route})
        verified.append(out)

    monkeypatch.setattr(ordinary_batch, 'require_post_edit_closure', verify_product_control)
    monkeypatch.setattr(sys, 'argv', ['score_admin', *slot_args(batch, digest(freeze), LABELS[0]), '--qualification'])
    score_admin.main()
    assert verified == [live]
    emitted = json.loads(capsys.readouterr().out.splitlines()[-1])
    prepared = batch/'pending-score-bindings'/LABELS[0]/'FREEZE.json'
    assert emitted['freeze_sha256'] == digest(prepared)
    approval = register_score(prepared, log/'product-control.test-approval.json',
                              prepared_sha=emitted['freeze_sha256'], batch_freeze=digest(freeze),
                              slot=LABELS[0], case=slot, source=SOURCE_TEXT)
    result = run(root, 'product-control-synthetic-score', score_command(prepared, approval))
    assert result.returncode == 0, result.stderr
    assert load(first_output(slot)/'RESULT.json')['scorer_invocations'] == 1
