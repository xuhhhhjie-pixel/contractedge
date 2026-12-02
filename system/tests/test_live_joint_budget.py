from pathlib import Path

from contractedge.graph_repair.harness import common_entry


def test_formal_entry_loads_registered_joint_budget():
    path = Path(__file__).resolve().parents[1] / 'configs/common-live-paid-research-5940-joint-budget.json'
    profile = common_entry.load_profile(path)
    assert profile['budget'] == {
        'calls': 24, 'tokens': 1_600_000, 'wall_seconds': 3600, 'finalization_seconds': 180}
    assert profile['request_capacity']['wire_limit_bytes'] == 262_144
    assert profile['request_capacity']['context_limit'] == 65_536
    assert profile['model']['max_output_tokens'] == 8192
    assert profile['pricing']['limit_cny'] == '5.00'


def test_native_live_format_rejection_remains_in_the_same_history():
    from copy import deepcopy
    from dataclasses import fields

    from minisweagent.agents.default import AgentConfig, DefaultAgent

    dsml = '<｜｜DSML｜｜ calls> <｜｜DSML｜｜ invoke name="bash">echo wrong</｜｜DSML｜｜ invoke>'

    class FixedModel:
        requests = []
        n_calls = 0
        cost = 0

        def get_template_vars(self):
            return {}

        def query(self, messages):
            self.requests.append(deepcopy(messages))
            self.n_calls += 1
            return {'content': dsml if self.n_calls == 1 else '```bash\necho COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\n```'}

    class Tool:
        executed = []

        def get_template_vars(self):
            return {}

        def execute(self, action):
            self.executed.append(action)
            return {'output': 'COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\n', 'returncode': 0}

    import yaml
    settings = yaml.safe_load((Path(__file__).resolve().parent /
        'graph_repair/livesweagent.fixture.yaml').read_text())['agent']
    allowed = {field.name for field in fields(AgentConfig)}
    settings = {k: v for k, v in settings.items() if k in allowed}
    settings.update(step_limit=0, cost_limit=0)
    model, tool = FixedModel(), Tool()
    status, _ = DefaultAgent(model, tool, **settings).run(
        'fixture', system='Linux', release='fixture', version='fixture', machine='fixture')
    assert status == 'Submitted'
    assert tool.executed == ['echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT']
    assert model.requests[1][-2]['content'] == dsml
    assert 'found 0 actions' in model.requests[1][-1]['content']
    assert 'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT' in model.requests[1][-1]['content']
