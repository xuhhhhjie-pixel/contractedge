"""Run both real Live routes on one public case using loopback fixture actions."""
import argparse
import json
from pathlib import Path
import shlex
import sys
from types import SimpleNamespace
from uuid import uuid4

from contractedge.contracts.permissions import target_permission_error
from contractedge.dataset.benchmark import editable_policy, file_sha
from contractedge.execution import published_helm
from contractedge.graph_repair.harness import common_entry

from live import SYSTEM, local_topology, private, render_configs, source_id, write
from qualify import find_bound_source, fixture

sys.path.insert(0, str(SYSTEM / 'scripts'))
from accept_common_live_single_loop import SUBMIT, case, payload  # noqa: E402


def qualify(root, out, case_id, target, anchor, comment, arms, scratch_root=None):
    source_id()
    out.mkdir(mode=0o700)
    device, _ = local_topology(out/'not-claimed', scratch_root)
    namespace = uuid4().hex
    for arm in arms:
        qualification = arm.lower()
        profile, argv, inputs, _, _, packet, task, text, route, config = render_configs(
            root, out, case_id, arm, qualification, device, synthetic=True,
            run_label=f'qualification-{namespace}-{case_id}-{arm}', scratch_root=scratch_root)
        if route is None:
            raise ValueError('Use the existing case-specific qualification for registered offline checks')
        if target_permission_error(target, editable_policy(task, config['public_runtime'])):
            raise ValueError('The neutral edit is not allowed by this benchmark')
        profile_path = out/f'{qualification}.profile.json'
        write(profile_path, profile)
        common_entry.load_profile(profile_path)
        research = arm == 'RESEARCH'
        command = ('ce-edit ' + json.dumps({'edits': [{'change_id': 'qualification', 'path': target,
                     'operation': 'MODIFY', 'old_text': anchor, 'new_text': anchor + '\n' + comment}]})) if research else (
            "printf '%s\\n' " + shlex.quote(comment) + " >> " + shlex.quote(target))

        def edit_body(body):
            latest = body['messages'][-1]['content']
            assert SUBMIT in latest and 'ce-public' in latest
            if research:
                location = find_bound_source(latest)
                assert location['start_line'] == 1 and location['quote'] == text.strip()
                assert all(word in latest for word in ('ce-m2', 'ce-edit', 'ABSTAINED', 'UNKNOWN'))
            else:
                assert 'Mechanically verified B-prime' not in latest
            return payload(command)

        def submit_body(body):
            messages = [message['content'] for message in body['messages']]
            if route['kind'] == 'published-build':
                latest = next(text for text in reversed(messages) if '<public_candidate_check>' in text)
                assert 'PUBLISHED_BUILD_ONLY' in latest and 'EXECUTION_PASS' in latest, 'Missing build feedback'
                if research:
                    assert all(word in latest for word in ('public_build', 'm6_coverage', 'UNKNOWN'))
            else:
                assert any('<returncode>0' in text for text in messages)
            return payload(SUBMIT)

        responses = [edit_body, submit_body]
        if route['kind'] != 'published-build':
            responses.insert(1, payload('ce-public'))
        if research:
            responses.insert(0, fixture(packet['documents'][0]))
        runtime, received = case(SimpleNamespace(out=out), qualification, responses,
                                 profile_path=profile_path, supervised_argv=argv,
                                 public_root=Path(inputs['public']), tools_root=Path(inputs['tools']))
        result = json.loads((runtime/'result.json').read_bytes())
        assert result['run_status'] == 'Submitted'
        delivery = json.loads((runtime/'delivery.json').read_bytes())
        assert delivery['status'] == 'SEALED' and delivery['paths'] == [target]
        assert delivery['behavior_scoring'] == 'NOT_RUN'
        assert next(m['RW'] for m in json.loads((runtime/'container.json').read_bytes())['mounts']
                    if m['Destination'] == '/testbed') == (not research)
        relative = ('candidate-checks/1' if route['kind'] == 'published-build' else 'public-checks/2')
        native = route['kind']=='published-dedicated'
        receipt = runtime / relative / ('observation.json' if native else 'raw/public_execution.json')
        observation = json.loads(receipt.read_bytes())
        assert observation['case_id'] == case_id and observation['status'] == 'EXECUTION_PASS'
        if native:
            assert observation['launcher']['returncode']==0 and not observation['launcher']['timed_out']
            assert observation['source_unchanged_by_public_build'] and observation['observations']
            assert observation['hidden_semantic_evaluation']=='NOT_RUN'
        else:
            assert observation['private_materials_loaded'] is False
            if route['kind'] == published_helm.ROUTE:
                public_runtime = config['public_runtime']
                assert [row['scenario'] for row in observation['scenarios']]==[
                    row['name'] for row in public_runtime['scenarios']]
                image = observation['published_helm_image']
                assert (image['published_reference']==public_runtime['runtime_image']
                        and image['image_id']==public_runtime['runtime_image'].split('@',1)[1]
                        and image['cpus']==public_runtime['resources']['cpus'])
        write(out / f'{arm}.verified.json', {
            'case_id': case_id, 'arm': arm, 'route': route, 'receipt_sha256': file_sha(receipt),
            'public_execution': observation, 'qualification': str(runtime), 'delivery': delivery,
            'local_fixed_responses': len(received), 'external_model_requests': 0, 'formal_scores': 0,
        })


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for label in ('root', 'out'):
        cli.add_argument('--' + label, type=Path, required=True)
    for label in ('case', 'target', 'anchor', 'comment'):
        cli.add_argument('--' + label, required=True)
    cli.add_argument('--scratch-root',type=Path)
    cli.add_argument('--arm', choices=('BASELINE', 'RESEARCH'), action='append')
    args = cli.parse_args()
    qualify(private(args.root), private(args.out), args.case, args.target, args.anchor, args.comment,
            args.arm or ('BASELINE', 'RESEARCH'), args.scratch_root)


if __name__ == '__main__':
    main()
