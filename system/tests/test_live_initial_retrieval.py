"""Phase boundary exercised through the formal entry with a fictional source tree."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from contractedge.dataset.benchmark import file_sha
from contractedge.graph_repair import m2
from contractedge.graph_repair.harness import common_checks, common_entry
from contractedge.retrieval.live_source import LIMITS

SYSTEM = Path(__file__).resolve().parents[1]
FIXTURE = 'def example():\n    return "original"\n'
EDIT = 'fixture-edit'
SUBMIT = 'fixture-submit'


def reply(action, thought='Read the requested source fact.'):
    return f'THOUGHT: {thought}\n\n```bash\n{action}\n```'


@pytest.mark.parametrize('phase,declared', [(True, True), (True, False), (False, False)])
def test_entry_early_edit_and_off_preserve_the_ordinary_observation(phase, declared, tmp_path, monkeypatch):
    profile = json.loads((SYSTEM/'configs/common-live-paid-research-5940-joint-budget.json').read_text())
    profile['pricing']['usage_kind'] = 'SYNTHETIC_LOCAL'
    profile['m2'] = dict(m2_retrieval=True,m2_summarizer='off',m2_checks=False,m2_dedupe=True,limits=LIMITS)
    if phase:
        profile['initial_retrieval'] = True
    template = SYSTEM/'tests/graph_repair/livesweagent.fixture.yaml'
    public, tools = tmp_path/'public', tmp_path/'tools'
    public.mkdir()
    tools.mkdir()
    profile.update(live_yaml_sha256=file_sha(template),tools_sha256=common_entry.tool_identity(tools))
    path = tmp_path/'profile.json'
    path.write_text(json.dumps(profile))
    archive_input = public/'task.md'
    requirement = 'Implement the stated result in the fictional example.'
    archive_input.write_text(requirement)
    case = profile['case']
    task = {'requirement_file':'task.md','environment_file':'env.json'}
    (public/'env.json').write_text('{}')
    monkeypatch.setattr(common_entry, 'public_task', lambda *_: (case, public, task, {'file_sha256':{}}))
    monkeypatch.setattr(common_entry, 'checked_public_file', lambda root, _, name: root/name)
    monkeypatch.setattr(common_entry, 'editable_policy', lambda *_: {'allowed_paths':['*.py']})
    monkeypatch.setattr(common_entry, 'docker_local', lambda *_: None)
    helper = tmp_path/'go-helper'
    helper.touch(mode=0o700)  # The fictional fixture exercises the existing Python AST route.
    sequence = []

    class Runner:
        def __init__(self,*_,**__):
            pass

        def prepare(self,case_id,workspace,_):
            source = workspace/'source'
            inputs = workspace/'inputs'
            inputs.mkdir(parents=True)
            (inputs/'task.md').write_bytes(archive_input.read_bytes())
            (inputs/'env.json').write_bytes((public/'env.json').read_bytes())
            source.mkdir()
            (source/'example.py').write_text(FIXTURE)
            subprocess.run(['git','init','-q',str(source)],check=True)
            subprocess.run(['git','-C',str(source),'add','.'],check=True)
            subprocess.run(['git','-C',str(source),'-c','user.name=Fixture','-c','user.email=fixture@example.test',
                            'commit','-qm','Synthetic Broken'],check=True)
            base = subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
            return {'source_root':str(source),'inputs_root':str(inputs),'baseline_commit':base,'case_id':case_id}

    class Checks:
        def __init__(self,*_,source,**__):
            self.previous_source = common_checks.source_tree_sha(source)

        def task(self, requirement, **_):
            return requirement

    class Environment:
        def __init__(self, *, source, source_reader, candidate_checks, **_):
            self.source, self.reader, self.candidate_checks = source, source_reader, candidate_checks
            self.identity = candidate_checks.previous_source

        def start(self):
            return dict(system='Linux',machine='fixture',release='fixture',version='fixture',node='fixture')

        def get_template_vars(self):
            return {}

        def execute(self, command):
            sequence.append(command)
            checks = self.candidate_checks
            if command.startswith('ce-m2 '):
                import time
                from contractedge.retrieval.live_source import encode
                result = self.reader.execute(command,checks.previous_source,time.monotonic()+10)
                return {'output':encode(result),'returncode':0}
            if command == EDIT:
                (self.source/'example.py').write_text(FIXTURE.replace('original','updated'))
                checks.previous_source = common_checks.source_tree_sha(self.source)
                assert checks.previous_source != self.identity
                return {'output':'edited','returncode':0,'system_observation':checks.previous_source}
            if command == SUBMIT:
                return {'output':'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT','returncode':0}
            raise AssertionError(command)

        def stop(self):
            return {'closed':True}

    captures = []
    edit_turn = 3 if declared else 2

    class Model:
        def __init__(self,*_,**__):
            self.n_calls = 0
            self.cost = 0
            self.money = SimpleNamespace(summary=lambda: {})
            self.provider = SimpleNamespace(entered=0)

        def get_template_vars(self):
            return {}

        def query(self,messages):
            self.n_calls += 1
            captures.append([dict(msg) for msg in messages])
            stage = [msg for msg in messages if msg['content']==m2.INITIAL_RETRIEVAL_HANDOFF]
            if self.n_calls==1:
                assert (m2.INITIAL_RETRIEVAL in messages[1]['content']) is phase
                assert not stage
                command = 'ce-m2 {"op":"find","symbol":"example","path":"example.py"}'
                return {'content':reply(command)}
            if self.n_calls==2:
                assert 'PYTHON_AST' in messages[-1]['content'] and not stage
                if declared:
                    return {'content':reply('ce-m2 {"op":"read","path":"example.py","start_line":1}')}
            if self.n_calls==edit_turn:
                if declared:
                    assert 'INVALID_OPERATION_OR_FIELDS' in messages[-1]['content'] and not stage
                return {'content':reply(EDIT,'EDIT: apply the fictional change.' if declared else 'Edit the fixture.')}
            assert len(stage)==int(phase)
            observation = messages[-2 if phase else -1]['content']
            assert '<public_candidate_check>' in observation
            assert len(sequence)==edit_turn and sequence[-1]==EDIT
            return {'content':reply(SUBMIT)}

    monkeypatch.setattr(common_entry, 'BenchmarkPublicRunner', Runner)
    monkeypatch.setattr(common_checks, 'CandidateChecks', Checks)
    monkeypatch.setattr(common_entry.common_runtime, 'CommonEnvironment', Environment)
    monkeypatch.setattr(common_entry.common_model, 'LiveModel', Model)
    monkeypatch.setattr(common_entry, 'seal', lambda *_: {'status':'SEALED'})
    out = tmp_path/'run'
    opts = SimpleNamespace(profile=path,out=out,public=public,tools=tools,live_yaml=template,
                           m2_go_parser=helper,m2_go_parser_sha256=file_sha(helper),endpoint='unused')
    assert common_entry.run(opts)==0
    assert len(captures)==edit_turn+1 and sequence[-1]==SUBMIT
    events = out/'agent-state/agent-events.jsonl'
    if phase:
        event, = [json.loads(line) for line in events.read_text().splitlines()]
        assert event['reason']==('declared_edit' if declared else 'candidate_changed')
        assert event['requests']==edit_turn
    else:
        assert not events.exists()
