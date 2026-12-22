"""Agent configuration: livesweagent.yaml unchanged, with the three-phase guide when enabled.

Only the "Recommended Workflow" section of the instance template is replaced; the system
template, rules, formatting help, observation and error templates stay Live's.
"""
from __future__ import annotations

import copy
import re

import yaml

START, END = '## Recommended Workflow', '## Important Rules'


def guide(v) -> str:
    parts = ['## Recommended Workflow (contract-graph guided)', '',
             'This is a cross-artifact repair: one configuration intent passes through several layers (declarations such as '
             'values keys, CRD fields, flags or env vars; templates or code that consume them; generated resources; runtime '
             'consumers). A fix is complete only when every consumer that should honour the intent does, and existing '
             'behaviour that should not change still holds. Do not wait for certainty before editing; iterate.', '']
    step = 1
    if v.graph or v.linkers:
        parts.append(f'{step}. Locate and map (keep it short). Use normal shell tools plus:')
        if v.graph or v.linkers:
            parts.append('   - `ce-search --text X [--scope DIR]` / `ce-search --symbol Name`, `ce-read HANDLE` or '
                         '`ce-read --path P --start N --end M`, `ce-follow HANDLE --selector pkg.Func` (Go imports)')
        if v.linkers:
            parts.append('   - `ce-links SEED` lists candidate cross-artifact edges (Helm values<->templates, Kustomize, Go '
                         'struct tags, CRD fields, env vars/flags, dependency APIs). SEED is a key, field, ENV name, '
                         '`path` or `path:line`.')
        if v.graph:
            parts.append('   - Record what matters: `ce-graph add-node --role CONFIG_DECLARATION|PRODUCTION_CONSUMER|'
                         'GENERATED_STATE|RUNTIME_CONSUMER|OBSERVED_STATE --path P --span START-END --anchor A`, '
                         '`ce-graph add-edge --type PROPAGATION|TRANSFORMATION|BINDING|SYNCHRONIZATION|RECONCILIATION '
                         '--from N1 --to N2 --status VIOLATED|EXPECTED|UNKNOWN --note "..."`, and behaviour that must '
                         'not change: `ce-graph preserve --edge E2 --scenario "..."`. `ce-graph show` prints the graph.')
        step += 1
    if v.closure or v.probes:
        parts.append(f'{step}. Closure and probes (cheap, once):')
        if v.closure:
            parts.append('   - `ce-closure E1` lists other consumers of the same declaration; decide each one with '
                         '`ce-graph decide --of E1 --candidate N3 --decision NEEDS_FIX|NO_FIX --reason "..."`.')
        if v.probes:
            parts.append('   - Write small probes for violated edges and preserved behaviour. `ce-probe gen` shows what is '
                         'missing. Prefer render/static checks: `ce-probe add --edge E1 --kind violate --cmd "helm template '
                         '/work/chart --set a.b=x | grep -q ..."` (runs through ce-run in the published runtime; add '
                         '`--local` for a check in /testbed). Then run `ce-probe calibrate` once: it runs new probes on the '
                         'original version (a violate probe must fail there, a preserve probe must pass) and drops the '
                         'others. Probe time is capped; do not spend long here.')
        step += 1
    loop = f'{step}. Edit and verify loop: edit the source, then run `ce-public`'
    loop += ' and `ce-probe run`.' if v.probes else '.'
    if v.graph and v.linkers:
        loop += (' After your first edit of a file, the executor links it to the declaration it consumes and lists other '
                 'consumers of the same declaration in a [ce-auto] note' +
                 ('; decide each listed consumer (NEEDS_FIX and edit it, or NO_FIX with a reason).' if v.closure else '.'))
    if v.attribution:
        loop += ' Failures are mapped back to graph nodes and edges automatically.'
    if v.checkpoint:
        loop += (' Every change is checkpointed automatically; `ce-ckpt list` shows them and `ce-rollback N|best` '
                 'restores one.')
    parts.append(loop)
    step += 1
    if v.stop_rule:
        parts.append(f'{step}. Submit with `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` (alone). Submitting runs the stop '
                     'rule automatically (`ce-submit --check` runs it earlier): the public check passes'
                     + (', calibrated probes pass' if v.probes else '') + (', closure candidates are decided' if v.closure else '')
                     + ' and the changed files follow the submission rules. Unmet items are reported back so you can '
                     'continue; near the end of the time budget the best candidate is submitted automatically.')
    else:
        parts.append(f'{step}. When the public check and your probes pass, submit with '
                     '`echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` (alone). `ce-submit --check` is available as a '
                     'self-check.')
    parts += ['', 'The ce-* commands are ready to use as described (each has --help); there is no need to read their '
                  'implementation or their state files. Tool state lives in /ce-state. Never leave helper scripts, notes '
                  'or test files under /testbed: every untracked file there is exported in the submitted patch.', '']
    return '\n'.join(parts)


def behavior_section(v) -> str:
    """Method note added before Live's rules; Live's own workflow text is left as it is."""
    parts = ['## Behaviour requirements' + (' and checks' if v.behavior_feedback else ''), '',
             'The executor extracts behaviour requirements from the public task text (and from public tests you read), '
             'each with a quoted source, and lists them in a `[ce-behavior]` note appended to a command output.']
    if v.behavior_feedback:
        parts[-1] += (' When an existing test matches a requirement, it runs that test automatically after your edits and '
                      'reports which requirement passed or failed on the current version. A check covers only the test it '
                      'names; a runtime or build failure says nothing about behaviour (fix the environment, not production '
                      'code, for it). An unseen failure is shown once more when you submit; nothing else blocks submission.')
    if v.behavior_examples:
        parts[-1] += (' When the public material gives concrete cases (such as a fixture\'s trigger and control cases), a '
                      'separate helper writes a small driver under /testbed/.contractedge-deps/ce-examples that runs the '
                      'production code on those cases; after each edit the executor runs it and reports each observed '
                      'value against the value the public material states (or, when it states none, against the original '
                      'version: a target case must change, a control case must not). Do not edit the driver.')
    parts[-1] += (' A requirement is only as reliable as its quote; use the notes as leads alongside your own reading and '
                  'the public check. Nothing needs to be done to trigger them.')
    return '\n'.join(parts + ['', ''])


def agent_config(live_yaml: str, variant, *, formal_live=False, prefer_m2=False, published_build_only=False,
                 keep_live_tools=False) -> dict:
    config = yaml.safe_load(live_yaml)
    cfg = copy.deepcopy(config['agent'])
    if variant.prompt == 'graph':
        template = cfg['instance_template']
        start, end = template.index(START), template.index(END)
        cfg['instance_template'] = template[:start] + guide(variant) + template[end:]
    elif variant.prompt != 'live':
        raise ValueError(f'unknown prompt {variant.prompt!r}')
    if published_build_only:
        cfg = published_build_config(cfg, keep_live_tools=keep_live_tools)
    elif keep_live_tools:
        raise ValueError('Keeping Live tools only modifies the published-build route')
    if getattr(variant, 'behavior_requirements', False):
        template = cfg['instance_template']
        end = template.index(END)
        cfg['instance_template'] = template[:end] + behavior_section(variant) + template[end:]
    if getattr(variant, 'm2_active', False):       # M2 abstaining: template untouched (byte-identical)
        from contractedge.graph_repair import m2
        template = cfg['instance_template']
        end = template.index(END)
        notes = m2.live_prompt_section(variant) if formal_live else m2.prompt_section(variant)
        if prefer_m2:
            notes += m2.REPAIR_PREFERENCE
        # The native instance is a Jinja template. Keep literal method JSON out
        # of its brace syntax by rendering one constant raw block.
        if notes:
            cfg['instance_template'] = template[:end] + '{% raw %}' + notes + '{% endraw %}' + template[end:]
    return {'config': config, 'agent': cfg}


LIVE_SUBMIT_COMMAND = "`echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`"


PUBLISHED_BUILD_WORKFLOW = f"""## Recommended Workflow

1. Read the public task and relevant implementation. Form a specific repair hypothesis you can check against the source.
2. Edit only implementation files allowed by the case contract and respect every forbidden path.
3. Use the registered public build check. Inspect its result and match the automatic receipt's candidate source identity to the change you are evaluating.
4. If the build fails, use its actual error output to revise the permitted implementation and check the revised candidate.
5. Use source-level review to check behavior against the public requirement. State which behavioral claims remain unverified by execution.
6. When finished, issue only the command {LIVE_SUBMIT_COMMAND}.

"""


def published_build_config(settings: dict, *, keep_live_tools: bool = False) -> dict:
    """Align the native Live workflow and feedback with the build-only route.

    ``keep_live_tools`` (rerun standard v3) replaces only the workflow section
    and keeps Live's runtime tool-creation guidance and reflection prompt.
    """
    template = settings['instance_template']
    start = template.index(START)
    end = template.index(END, start)
    template = template[:start] + PUBLISHED_BUILD_WORKFLOW + template[end:]
    if keep_live_tools:
        return {**settings, 'instance_template': template}
    template = template.replace(
        'You can execute bash commands and edit files to implement the necessary changes.',
        'Use Bash to inspect the workspace. Any example or file-writing action is subject to the case edit policy.',
        1,
    )
    template = re.sub(
        r'\n## (?:Useful command examples|Creating your own tools)[^\n]*\n.*?(?=\n## |\Z)',
        '',
        template,
        flags=re.DOTALL,
    )

    observation = settings['action_observation_template'].replace(
        'Reflect on the previous trajectories and decide if there are any tools you can create to help you with the current task.\n'
        "Note that just because you can use basic bash commands doesn't mean you should not create any tools that can still be helpful.",
        'Use this observation to check your repair hypothesis or refine the permitted implementation.',
    ).replace(
        'use head, tail, sed or create a tool to view a smaller number of lines selectively.',
        'use head, tail or sed to view a smaller number of lines selectively.',
    )
    return {**settings, 'instance_template': template, 'action_observation_template': observation}
