"""Formal entry for the common Live loop and its current-source delivery."""
import argparse
import dataclasses
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import subprocess
import sys
import time
from types import SimpleNamespace

import minisweagent
from minisweagent.agents.default import AgentConfig
import yaml

from contractedge.dataset.benchmark import checked_public_file, confined, editable_policy, file_sha, public_task
from contractedge.execution.public import BenchmarkPublicRunner
from contractedge.execution import field_observation, frozen_scratch, kubebuilder_product, published_helm, published_native
from contractedge.graph_repair.harness import bridge_checks, investigation, post_edit_public_pair, public_feedback
from contractedge.graph_repair import agent, m2 as m2_prompt
from contractedge.graph_repair.config import variant
from contractedge.graph_repair.prompts.build import END, agent_config
from contractedge.graph_repair.state import write_json
from contractedge.retrieval import live_source
from contractedge.graph_repair.harness import common_checks, common_model, common_paid, common_runtime
from contractedge.graph_repair.harness import rerun_standard
from contractedge.graph_repair.harness.common_runtime import remaining


def tool_identity(root):
    files = {}
    for path in sorted(root.rglob('*')):
        parts = path.relative_to(root).parts
        if '__pycache__' in parts or path.suffix == '.pyc':
            continue
        if path.is_symlink():
            raise ValueError('Public tools contain a symlink')
        if path.is_file():
            files[path.relative_to(root).as_posix()] = file_sha(path)
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def published_build(profile):
    return common_paid.published_build(profile)


PUBLIC_DEPENDENCY_LOCATOR = post_edit_public_pair.LOCATOR_VERSION


def validate_public_dependency_locator(profile):
    if 'public_dependency_locator' in profile and (
            profile['public_dependency_locator'] != PUBLIC_DEPENDENCY_LOCATOR
            or profile.get('shared_public', {}).get('kind') != 'published-bridge'):
        raise ValueError('Public dependency locator requires the versioned published bridge profile')


def public_dependency_note(profile, environment):
    if 'public_dependency_locator' not in profile:
        return ''
    validate_public_dependency_locator(profile)
    archives = sorted({mount['archive'] for mount in environment.get('public_mounts', [])
                       if 'archive' in mount})
    if not archives:
        return ''
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)*', name)
               for name in archives):
        raise ValueError('Invalid public dependency archive name for the method shell')
    paths = ', '.join(f'`/inputs/{name}`' for name in archives)
    return ('\n\nRead-only public dependency archives in the method shell: ' + paths
            + '. Use `tar -tf ARCHIVE` to locate members under the needed dependency and '
              '`tar -xOf ARCHIVE MEMBER` to read a named member. The paths where the bridge '
              'unpacks these archives apply only inside the bridge, not in the method shell. '
              'M2 reads repository files. Use read-only Bash for archived dependency members.')


def load_profile(path):
    profile = json.loads(path.read_text())
    if profile['schema'] != 'contractedge.common_live_local.v1':
        raise ValueError('Unsupported common entry profile')
    common_runtime.shell_environment(profile.get('tools', {}), profile.get('method_image'))
    investigation.validate(profile)
    public_feedback.validate(profile)
    feedback_field = common_runtime.PUBLIC_EXECUTION_FEEDBACK_FIELD
    if feedback_field in profile and profile[feedback_field] != common_runtime.PUBLIC_EXECUTION_FEEDBACK_VERSION:
        raise ValueError('Unsupported public execution feedback format')
    for group, names in {
        'model': ('request_seconds', 'max_output_tokens'),
        'budget': ('calls', 'tokens', 'wall_seconds', 'finalization_seconds'),
        'tools': ('public_seconds', 'shell_seconds'),
        'resources': ('cpus', 'memory_bytes', 'pids'),
    }.items():
        for name in names:
            value = profile[group][name]
            if type(value) is not int or value <= 0:
                raise ValueError(f'{group}.{name} must be a positive integer')
    if 'request_capacity' in profile:
        capacity = profile['request_capacity']
        if set(capacity) != {'wire_limit_bytes', 'context_limit', 'fee_limit_micro_cny'} or any(
                type(value) is not int or value <= 0 for value in capacity.values()):
            raise ValueError('Invalid registered request capacity')
    usage_kind = profile['pricing']['usage_kind']
    if published_build(profile):
        spec = profile['research']
        check = spec['m4']
        if (set(spec) != {'editing', 'm4'} or spec['editing'] != 'native-shell'
                or any(k in profile for k in ('initial_retrieval','m2_prefer','supplied_source','m2_usage_task'))
                or set(check) != {'kind','environment_sha256','scenario'}
                or not re.fullmatch(r'[0-9a-f]{64}', check['environment_sha256'])
                or not re.fullmatch(r'[A-Za-z0-9_.-]+', check['scenario'])):
            raise ValueError('Published build qualification requires the ordinary native Live route')
        if usage_kind == 'PROVIDER_REPORTED':
            case = profile['case']
            if (not re.fullmatch(r'[0-9a-f]{40}', case.get('dataset_main', ''))
                    or not isinstance(case.get('dataset_release'), str) or not case['dataset_release'].strip()
                    or not re.fullmatch(r'[0-9a-f]{64}', case.get('public_manifest_sha256', ''))
                    or not re.fullmatch(r'[0-9a-f]{64}', profile.get('implementation_sha256', ''))):
                raise ValueError('Paid published builds require a frozen release and implementation')
    shared = profile.get('shared_public')
    native = isinstance(shared, dict) and shared.get('kind') == 'published-dedicated'
    shared_fields = {'kind','environment_sha256','scenario'} | ({'native_tools_sha256'} if native else set())
    if 'shared_public' in profile and (
            not isinstance(shared, dict) or set(shared) != shared_fields
            or shared['kind'] not in {'published-build','published-bridge','published-dedicated',published_helm.ROUTE}
            or native and not re.fullmatch('[a-f0-9]{64}', shared['native_tools_sha256'])
            or not re.fullmatch('[a-f0-9]{64}', shared['environment_sha256'])
            or not re.fullmatch('[A-Za-z0-9_.-]+', shared['scenario'])
            or published_build(profile) or 'ordinary_batch' in profile
            or (usage_kind == 'PROVIDER_REPORTED' and 'fusion_pair' not in profile)
            or ('research' in profile and ('research_fusion' not in profile
                or profile['research']['m4']['kind'] not in (
                    {'unregistered', bridge_checks.KIND} if shared['kind'] == 'published-bridge'
                    else {'unregistered'})))):
        raise ValueError('Unsupported shared public execution registration')
    validate_public_dependency_locator(profile)
    if 'm2' in profile:
        m2 = profile['m2']
        if (not isinstance(m2, dict) or set(m2) != {
                'm2_retrieval', 'm2_summarizer', 'm2_checks', 'm2_dedupe', 'limits'}
                or any(type(m2[k]) is not bool for k in ('m2_retrieval', 'm2_checks', 'm2_dedupe'))
                or m2['m2_summarizer'] != 'off' or m2['m2_checks']
                or m2['m2_retrieval'] != m2['m2_dedupe']
                or m2['limits'] != live_source.LIMITS):
            raise ValueError('Unsupported formal Live M2 configuration')
        if 'research' not in profile:
            raise ValueError('The M2 comparison profile requires the research route')
        m2_pair = profile.get('action_budget_diagnostic') == common_paid.PUBLISHED_BUILD_M2_PAIR
        if published_build(profile) and m2['m2_retrieval'] != m2_pair:
            raise ValueError('Published-build M2 requires the active arm of the registered pair')
    if 'm2_prefer' in profile and (profile['m2_prefer'] is not True
            or not profile.get('m2', {}).get('m2_retrieval') or 'm2_usage_task' in profile):
        raise ValueError('M2 repair guidance requires the complete M2-enabled repair route')
    if 'initial_retrieval' in profile and (
            profile['initial_retrieval'] is not True
            or not profile.get('m2', {}).get('m2_retrieval')
            or 'm2_usage_task' in profile or 'supplied_source' in profile):
        raise ValueError('Initial retrieval requires M2-enabled repair and no supplied source')
    if 'supplied_source' in profile:
        supplied = profile['supplied_source']
        if (not profile.get('m2', {}).get('m2_retrieval') or 'm2_usage_task' in profile
                or not isinstance(supplied, dict) or set(supplied) != {'file', 'sha256'}):
            raise ValueError('Supplied source requires the editable M2-enabled research configuration')
    if 'm2_usage_task' in profile:
        if (not profile.get('m2', {}).get('m2_retrieval') or not isinstance(profile['m2_usage_task'], dict)
                or set(profile['m2_usage_task']) != {'file', 'sha256'}
                or profile['budget']['calls'] > 4):
            raise ValueError('An M2 usage diagnostic requires active retrieval and at most four calls')
    if 'research' in profile and 'request_capacity' not in profile:
        raise ValueError('Research requires explicit request capacity')
    if profile['budget']['finalization_seconds'] >= profile['budget']['wall_seconds']:
        raise ValueError('The action window must leave a finalization reserve')
    if not isinstance(profile['model']['id'], str) or not profile['model']['id'].strip():
        raise ValueError('An explicit model ID is required')
    temperature = profile['model']['temperature']
    if type(temperature) not in (int, float) or not math.isfinite(temperature) or temperature < 0:
        raise ValueError('Invalid model temperature')
    if not re.fullmatch('sha256:[0-9a-f]{64}', profile['method_image']):
        raise ValueError('The method container image ID must be pinned')
    if usage_kind == 'PROVIDER_REPORTED':
        common_paid.validate_profile(profile)
    elif usage_kind != 'SYNTHETIC_LOCAL':
        raise ValueError('Specify whether accounting is synthetic or provider reported')
    if 'fusion_pair' in profile:
        pair = profile['fusion_pair']
        if (usage_kind != 'PROVIDER_REPORTED'
                or not re.fullmatch('[a-f0-9]{64}', profile['case'].get('public_manifest_sha256', ''))
                or not re.fullmatch('[a-f0-9]{40}', profile['case'].get('dataset_main', ''))
                or ((pair['arm'] in {'RESEARCH', *bridge_checks.ARMS}) != ('research_fusion' in profile))
                or (pair['arm'] == 'BASELINE' and any(key in profile for key in
                     ('research', 'm2', 'm2_prefer', 'initial_retrieval', 'supplied_source', 'm2_usage_task')))):
            raise ValueError('The fusion pair must keep distinct ordinary and full research routes')
    if kubebuilder_product.OPTION in profile and profile.get(post_edit_public_pair.MARKER) not in post_edit_public_pair.PRODUCT_POLICIES:
        raise ValueError('The product validation requires its dedicated research comparison')
    if (live_source.READ_PRESENTATION_FIELD in profile
            and profile.get(post_edit_public_pair.MARKER) != post_edit_public_pair.PRODUCT_READ_PAIR):
        raise ValueError('M2 read presentation requires its frozen research comparison')
    if (post_edit_public_pair.OPTION in profile or post_edit_public_pair.MARKER in profile
            or post_edit_public_pair.policy_for(profile) is not None):
        direction = profile.get('fusion_pair', {}).get('arm', 'TREATMENT')
        post_edit_public_pair.verify_profile(profile, direction, qualification=usage_kind == 'SYNTHETIC_LOCAL')
    elif 'fusion_pair' in profile and profile['fusion_pair']['arm'] in bridge_checks.ARMS:
        bridge_checks.verify_profile(profile, profile['fusion_pair']['arm'], bridge_checks.profile_policy(profile))
    if 'research_fusion' in profile:
        from contractedge.graph_repair.harness import research_fusion
        research_fusion.validate_profile(profile)
    if 'ordinary_batch' in profile and (usage_kind!='PROVIDER_REPORTED' or not published_build(profile)
            or ('m2' in profile and profile.get('action_budget_diagnostic') != common_paid.PUBLISHED_BUILD_M2_PAIR)):
        raise ValueError('An ordinary batch requires the paid published-build route with M2 disabled outside its pair')
    return profile


def verify_paid_build_inputs(profile, public, directory, manifest, environment):
    if file_sha(public / 'manifest.jsonl') != profile['case']['public_manifest_sha256']:
        raise ValueError('Published build membership differs from the frozen release')
    implementation = profile.get('fusion_pair', profile)['implementation_sha256']
    if tool_identity(Path(__file__).resolve().parents[2]) != implementation:
        raise ValueError('Published build implementation differs from the frozen profile')
    if (environment.get('platform') != 'linux/amd64'
            or not re.fullmatch(r'.+@sha256:[0-9a-f]{64}', environment.get('runtime_image', ''))
            or profile['tools']['public_seconds'] > environment['timeout_seconds']):
        raise ValueError('Paid published build requires its pinned image, platform and time limit')
    from contractedge.execution.published_build_compat import valid_published_mounts
    if not valid_published_mounts(environment.get('public_mounts', []), manifest.get('file_sha256', {}),
                                  allow_scratch='fusion_pair' in profile):
        raise ValueError('Paid published build requires registered read-only public dependencies or a registered temporary dependency mount')
    for name in manifest['files']:
        checked_public_file(directory, manifest, name)


def docker_local(deadline):
    selected = os.environ.get('DOCKER_HOST')
    if not selected or not selected.startswith('unix:///') or os.environ.get('DOCKER_CONTEXT'):
        raise ValueError('Select the local rootless Docker socket explicitly via DOCKER_HOST')
    if not Path(selected.removeprefix('unix://')).is_socket():
        raise ValueError('The selected local Docker socket does not exist')
    result = subprocess.check_output(['docker', 'info', '--format', '{{json .SecurityOptions}}'],
                                     timeout=min(10, remaining(deadline)), text=True)
    if 'name=rootless' not in json.loads(result):
        raise ValueError('The common method requires rootless Docker')
    return selected


def git(source, deadline, *args, index=None, data=None, excludes_file=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1', GIT_OPTIONAL_LOCKS='0')
    if index is not None:
        env['GIT_INDEX_FILE'] = str(index)
    return subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-C', str(source),
                           *(['-c', 'core.excludesFile='+excludes_file] if excludes_file else []), *args],
                          input=data, timeout=remaining(deadline), env=env,
                          capture_output=True, check=True).stdout


def current_tree(source, index, baseline, deadline):
    git(source, deadline, 'read-tree', baseline, index=index)
    git(source, deadline, 'add', '-A', '--', '.', index=index)
    return git(source, deadline, 'write-tree', index=index).decode().strip()


def validate_patch(patch, tools, policy):
    sys.path.append(str(tools))
    try:
        import scorer.patches as validator
        if Path(validator.__file__).resolve() != tools / 'scorer' / 'patches.py':
            raise ValueError('The published patch validator was shadowed')
        return validator.validate_submission(patch, SimpleNamespace(
            patchable_paths=policy['allowed_paths'], forbidden_paths=policy['forbidden_paths'],
        ))
    finally:
        sys.path.remove(str(tools))


def delivery_entries(root, *, exclude_git=False):
    """List physical entries without following links or hiding an unreadable directory."""
    def fail(error):
        raise error

    entries = {}
    for directory, dirs, files in os.walk(root, onerror=fail):
        directory = Path(directory)
        if directory == root and exclude_git:
            if '.git' in dirs:
                dirs.remove('.git')
            if '.git' in files:
                files.remove('.git')
        for name in dirs + files:
            item = directory / name
            entries[item.relative_to(root)] = item.lstat()
    return entries


def native_executable(path, info):
    # Recognize a Linux ELF executable/shared-object image with an entry point
    # and a loadable segment. Source text and arbitrary ignored data stay put.
    if not info.st_mode & 0o111 or info.st_mode & 0o7000 or info.st_size < 64:
        return False
    with path.open('rb') as stream:
        header = stream.read(64)
        if (header[:4] != b'\x7fELF' or header[4] not in (1, 2)
                or header[5] not in (1, 2) or header[6] != 1):
            return False
        endian = '<' if header[5] == 1 else '>'
        is_64 = header[4] == 2
        kind, machine, version, entry, phoff, _, _, size, phsize, phnum, *_ = struct.unpack_from(
            endian + ('HHIQQQIHHHHHH' if is_64 else 'HHIIIIIHHHHHH'), header, 16)
        if (kind not in (2, 3) or not machine or version != 1 or not entry
                or size != (64 if is_64 else 52) or phsize != (56 if is_64 else 32)
                or not 0 < phnum <= 1024 or not size <= phoff <= info.st_size - phsize * phnum):
            return False
        stream.seek(phoff)
        table = stream.read(phsize * phnum)
    return len(table) == phsize * phnum and any(
        struct.unpack_from(endian + 'I', table, i * phsize)[0] == 1 for i in range(phnum))


def native_shared_object(path, info):
    # A Linux ELF shared object (ET_DYN) with a loadable segment, such as a Go
    # plugin that a project's own tests build. It needs no entry point or
    # execute bit. Opt-in for the baseline rerun standard only.
    if info.st_mode & 0o7000 or info.st_size < 64:
        return False
    with path.open('rb') as stream:
        header = stream.read(64)
        if (header[:4] != b'\x7fELF' or header[4] not in (1, 2)
                or header[5] not in (1, 2) or header[6] != 1):
            return False
        endian = '<' if header[5] == 1 else '>'
        is_64 = header[4] == 2
        kind, machine, version, _, phoff, _, _, size, phsize, phnum, *_ = struct.unpack_from(
            endian + ('HHIQQQIHHHHHH' if is_64 else 'HHIIIIIHHHHHH'), header, 16)
        if (kind != 3 or not machine or version != 1
                or size != (64 if is_64 else 52) or phsize != (56 if is_64 else 32)
                or not 0 < phnum <= 1024 or not size <= phoff <= info.st_size - phsize * phnum):
            return False
        stream.seek(phoff)
        table = stream.read(phsize * phnum)
    return len(table) == phsize * phnum and any(
        struct.unpack_from(endian + 'I', table, i * phsize)[0] == 1 for i in range(phnum))


def relocatable_object(path, info):
    """Recognize a bounded ELF ET_REL section table, without loading the file."""
    if info.st_size < 64 or stat.S_IMODE(info.st_mode) != 0o644:
        return False
    with path.open('rb') as stream:
        data = stream.read(64)
        if (len(data) != 64 or data[:4] != b'\x7fELF' or data[4] not in (1, 2)
                or data[5] not in (1, 2) or data[6] != 1):
            return False
        wide = data[4] == 2
        order = '<' if data[5] == 1 else '>'
        header = struct.unpack_from(order + ('HHIQQQIHHHHHH' if wide else 'HHIIIIIHHHHHH'), data, 16)
        kind, machine, version, entry, phoff, offset, _, size, _, phnum, width, count, names = header
        section = struct.Struct(order + ('IIQQQQIIQQ' if wide else '10I'))
        if (kind != 1 or not machine or version != 1 or entry or phoff or phnum
                or size != (64 if wide else 52) or width != section.size
                or not 0 < names < count <= 4096 or not size <= offset <= info.st_size - width * count):
            return False
        stream.seek(offset)
        table = stream.read(width * count)
    if len(table) != width * count or any(table[:width]):
        return False
    sections = list(section.iter_unpack(table))
    if sections[names][1] != 3 or sections[names][5] == 0:  # section name string table
        return False
    for name, typ, _, _, start, length, *_ in sections[1:]:
        if name >= sections[names][5] or (typ != 8 and start + length > info.st_size):
            return False
    return {1, 2}.issubset({s[1] for s in sections})  # PROGBITS and SYMTAB


def build_options_record(source, replay, original, deadline):
    rule = Path('Makefile')
    if rule not in original or not stat.S_ISREG(original[rule].st_mode):
        return False
    content = (replay / rule).read_bytes()
    if (not re.search(rb'(?m)^\.build_opts:', content)
            or (source / rule).is_symlink() or not (source / rule).is_file()
            or (source / rule).read_bytes() != content
            or git(replay, deadline, 'cat-file', 'blob', 'HEAD:Makefile') != content):
        return False
    return bool(re.fullmatch(rb"'[A-Za-z0-9 _.=+/-]+'\n", (source / '.build_opts').read_bytes()))


def frozen_ignore_rules(replay, regular, deadline):
    try:
        wire = git(replay, deadline, 'check-ignore', '-v', '-z', '--stdin',
                   data=b'\0'.join(sorted(regular)) + b'\0', excludes_file='/dev/null')
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        wire = b''
    fields = wire.rstrip(b'\0').split(b'\0') if wire else []
    if len(fields) % 4:
        raise ValueError('Invalid Git ignore evidence')
    verified = {}
    rules = {}
    for source, line, pattern, filename in zip(*(iter(fields),) * 4):
        rule = Path(os.fsdecode(source))
        if (rule.is_absolute() or '..' in rule.parts or '.git' in rule.parts
                or rule.name != '.gitignore' or pattern.startswith(b'!')):
            continue
        if rule not in verified:
            path = replay / rule
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(replay):
                raise ValueError('Invalid frozen Git ignore file')
            content = path.read_bytes()
            if content != git(replay, deadline, 'cat-file', 'blob', 'HEAD:' + rule.as_posix()):
                raise ValueError('Git ignore rule changed from Broken')
            verified[rule] = hashlib.sha256(content).hexdigest()
        rules[filename] = {'file': rule.as_posix(), 'line': int(line),
                           'pattern': os.fsdecode(pattern), 'sha256': verified[rule]}
    if rules.keys() != regular:
        raise ValueError('Extra executables do not have frozen Git ignore evidence')
    return rules


class UnclassifiedResidue(ValueError):
    """An extra physical object outside the current delivery allowlist."""


class LocalDeliveryFailure(ValueError):
    def __init__(self, witness):
        super().__init__('Confirmed CPython import cache prevented delivery')
        self.witness = witness


def quarantine_patch_extras(source, replay, out, index, policy, deadline, *, shared_objects=False):
    """Preserve candidate-only build artifacts that have independent delivery evidence."""
    from contractedge.graph_repair.submit import matches

    if (source != source.resolve(strict=True) or replay != replay.resolve(strict=True)
            or source == replay or source.is_relative_to(replay) or replay.is_relative_to(source)
            or out != out.resolve(strict=True) or out.is_relative_to(source) or out.is_relative_to(replay)):
        raise ValueError('Invalid delivery tree boundaries')
    original = delivery_entries(replay, exclude_git=True)
    candidate = delivery_entries(source, exclude_git=True)
    missing = original.keys() - candidate.keys()
    if any(stat.S_ISDIR(original[p].st_mode) for p in missing):
        # An empty Broken directory has no Git representation.
        raise ValueError('Candidate removed a physical replay directory')
    extras = candidate.keys() - original.keys()
    if not extras:
        return
    if any(stat.S_IFMT(candidate[p].st_mode) != stat.S_IFMT(original[p].st_mode)
           for p in candidate.keys() & original.keys()):
        raise ValueError('Candidate and replay disagree on physical path type')
    tracked = set(git(source, deadline, 'ls-files', '-z', index=index).split(b'\0'))
    entries = {}
    regular = set()
    for rel in sorted(extras):
        remaining(deadline)
        name = rel.as_posix()
        name.encode('utf-8')
        info = candidate[rel]
        wire_name = os.fsencode(name)
        if '.git' in rel.parts:
            raise ValueError('An extra nested Git path cannot be quarantined')
        if (wire_name in tracked or matches(name, policy['allowed_paths'])
                or matches(name, policy.get('forbidden_paths', ()))):
            raise ValueError(f'Extra physical candidate entry conflicts with the declared edit scope or index: {name}')
        if stat.S_ISDIR(info.st_mode):
            entry = {'kind': 'directory', 'reason': 'DIRECTORY_WITH_ONLY_ELIGIBLE_RESIDUES'}
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            path = source / rel
            sibling = rel.with_suffix('.c')
            if native_executable(path, info):
                reason = 'NATIVE_EXECUTABLE_OUTSIDE_PATCH_WITH_FROZEN_IGNORE'
            elif (rel.suffix == '.o' and sibling in original and sibling in candidate
                  and stat.S_ISREG(original[sibling].st_mode) and os.fsencode(sibling) in tracked
                  and relocatable_object(path, info)):
                reason = 'RELOCATABLE_OBJECT_WITH_TRACKED_SOURCE_AND_FROZEN_IGNORE'
            elif (name == '.build_opts' and stat.S_IMODE(info.st_mode) == 0o644
                  and 0 < info.st_size <= 4096 and build_options_record(source, replay, original, deadline)):
                reason = 'BUILD_OPTIONS_WITH_FROZEN_RULE_AND_OBJECT'
            elif shared_objects and native_shared_object(path, info):
                reason = 'NATIVE_SHARED_OBJECT_OUTSIDE_PATCH_WITH_FROZEN_IGNORE'
            else:
                raise UnclassifiedResidue(f'Unexpected extra physical candidate entry: {name}')
            regular.add(wire_name)
            entry = {'kind': 'file', 'bytes': info.st_size, 'sha256': file_sha(path), 'reason': reason}
        else:
            raise UnclassifiedResidue(f'Unexpected extra physical candidate entry: {name}')
        entries[name] = {**entry, 'mode': stat.S_IMODE(info.st_mode)}
    if (entries.get('.build_opts', {}).get('reason') == 'BUILD_OPTIONS_WITH_FROZEN_RULE_AND_OBJECT'
            and not any(v['reason'] == 'RELOCATABLE_OBJECT_WITH_TRACKED_SOURCE_AND_FROZEN_IGNORE'
                        for v in entries.values())):
        raise UnclassifiedResidue('Build options lack an independently recognized object file')
    if regular:
        rules = frozen_ignore_rules(replay, regular, deadline)
        for name, rule in rules.items():
            entries[os.fsdecode(name)]['ignore'] = rule

    quarantine = out / 'delivery-scratch-artifacts'
    quarantine.mkdir(mode=0o700)
    manifest = out / 'delivery-scratch-artifacts.json'
    record = {'root': quarantine.name, 'entries': entries}
    common_paid.durable_json(manifest, {**record, 'state': 'PLANNED'})
    sync = {quarantine}
    for rel in sorted(extras):
        if rel.parent in extras:
            continue
        remaining(deadline)
        target = quarantine / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        (source / rel).rename(target)
        sync.add((source / rel).parent)
        sync.update(parent for parent in target.parents if parent.is_relative_to(quarantine))
        for path in (target.rglob('*') if target.is_dir() else (target,)):
            remaining(deadline)
            if path.is_dir():
                sync.add(path)
            else:
                with path.open('rb') as stream:
                    os.fsync(stream.fileno())
    for directory in sync:
        remaining(deadline)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    common_paid.durable_json(manifest, {**record, 'state': 'QUARANTINED'})
    return {'file': manifest.name, 'sha256': file_sha(manifest)}


def verify_quarantined_scratch(live, receipt):
    """Check the retained evidence before creating the scoring binding."""
    manifest = live / 'delivery-scratch-artifacts.json'
    if (manifest.is_symlink() or receipt != {'file': manifest.name, 'sha256': file_sha(manifest)}):
        raise ValueError('Quarantined scratch receipt differs from the sealed delivery')
    saved = json.loads(manifest.read_bytes())
    root = live / 'delivery-scratch-artifacts'
    if (saved['state'] != 'QUARANTINED' or saved['root'] != root.name
            or root.is_symlink() or not root.is_dir()):
        raise ValueError('Quarantined scratch evidence is incomplete')
    entries = delivery_entries(root)
    expected = set()
    for name, entry in saved['entries'].items():
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts or rel == Path('.'):
            raise ValueError('Invalid quarantined artifact path')
        expected.add(rel)
        expected.update(p for p in rel.parents if p != Path('.'))
        info = entries.get(rel)
        if info is None or stat.S_IMODE(info.st_mode) != entry['mode']:
            raise ValueError(f'Quarantined scratch evidence differs: {name}')
        if entry['kind'] == 'file':
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != entry['bytes']
                    or file_sha(root / rel) != entry['sha256']):
                raise ValueError(f'Quarantined scratch file differs: {name}')
        elif entry['kind'] != 'directory' or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f'Quarantined scratch directory differs: {name}')
    if entries.keys() != expected:
        raise ValueError('Quarantined scratch tree differs from its inventory')
    return manifest


def apply_clean_replay(source, patch, deadline):
    # Git only represents the executable bit. Some published Broken files
    # additionally carry group-write mode. Keep the permissions of existing
    # regular files for the validated content-only patch.
    source = Path(source).resolve(strict=True)
    modes = {}
    for name in patch.changed_paths:
        candidate = source / name
        if candidate.resolve() != candidate:
            raise ValueError('Validated replay path traverses a symlink')
        if candidate.is_file() and not candidate.is_symlink():
            modes[candidate] = candidate.stat().st_mode & 0o777
    git(source, deadline, 'apply', '--index', '--whitespace=nowarn', '-', data=patch.raw)
    for candidate, mode in modes.items():
        if (not candidate.is_symlink() and candidate.is_file()
                and (candidate.stat().st_mode & 0o111) == (mode & 0o111)
                and (candidate.stat().st_mode & 0o777) != mode):
            candidate.chmod(mode)


def seal(out, runner, prepared, workspace, tools, policy, deadline, closed, *, isolate_local=False,
         shared_objects=False):
    if (closed.get('status') != 'CONFIRMED' or closed.get('dispatch_closed') is not True
            or closed.get('remaining') != [] or type(closed.get('confirmed_at_monotonic')) not in (float, int)
            or not 0 <= closed['confirmed_at_monotonic'] <= time.monotonic()):
        raise ValueError('Delivery requires confirmed writer closure')
    source = Path(prepared['source_root'])
    base = prepared['baseline_commit']
    base_tree = git(source, deadline, 'rev-parse', base + '^{tree}').decode().strip()
    index = out / 'delivery.index'
    before = current_tree(source, index, base, deadline)
    prepatch = out / 'pre_clean.patch'
    runner.timeout_seconds = remaining(deadline)
    runner.export(workspace, prepatch, out / 'export-before')
    raw = git(source, deadline, 'diff', '--raw', '-z', '--no-renames', base_tree, before).split(b'\0')
    if any(any(mode in entry.split()[0:2] for mode in (b':120000', b'120000', b':160000', b'160000'))
           for entry in raw[::2]):
        raise ValueError('Changed symlinks or nested repositories cannot be automatically sealed')
    clean_root = out / 'cleanup-input'
    clean_root.mkdir()
    (out / 'cleanup-state').mkdir()
    write_json(clean_root / 'run.json', {'baseline_commit': base, 'policy': {
        'patchable_paths': policy['allowed_paths'], 'forbidden_paths': policy['forbidden_paths'],
    }})
    env = {**os.environ, 'CE_WORKSPACE': str(source), 'CE_STATE': str(out / 'cleanup-state'),
           'CE_INPUTS': str(clean_root)}
    cleanup = subprocess.check_output([
        sys.executable, '-c', 'import json; from contractedge.graph_repair.submit import clean; print(json.dumps(clean()))',
    ], env=env, timeout=remaining(deadline), text=True)
    cleaned = json.loads(cleanup)
    write_json(out / 'cleanup.json', {'before_tree': before, **cleaned})
    candidate = current_tree(source, index, base, deadline)
    if candidate != cleaned['tree']:
        raise ValueError('Cleanup tree differs from the candidate')
    pending = out / 'candidate.pending.patch'
    runner.timeout_seconds = remaining(deadline)
    runner.export(workspace, pending, out / 'export-after')
    validated = validate_patch(pending.read_bytes(), tools, policy)
    replay_workspace = out / 'clean-broken'
    runner.timeout_seconds = remaining(deadline)
    replay = runner.prepare(prepared['case_id'], replay_workspace, out / 'prepare-replay')
    replay_source = Path(replay['source_root'])
    if git(replay_source, deadline, 'rev-parse', 'HEAD^{tree}').decode().strip() != base_tree:
        raise ValueError('Replay is not the frozen Broken tree')
    if validated.raw:
        apply_clean_replay(replay_source, validated, deadline)
    replayed_tree = git(replay_source, deadline, 'write-tree').decode().strip()
    if replayed_tree != candidate or current_tree(source, index, base, deadline) != candidate:
        raise ValueError('Final candidate or replay tree mismatch')
    try:
        scratch = quarantine_patch_extras(source, replay_source, out, index, policy, deadline,
                                          shared_objects=shared_objects)
    except UnclassifiedResidue:
        if isolate_local:
            from contractedge.graph_repair.harness import delivery_isolation
            evidence = delivery_isolation.classify(source,replay_source,index,policy,deadline)
            if evidence:
                raise LocalDeliveryFailure({
                    'type':delivery_isolation.CACHE_ONLY, 'classification':evidence,
                    'candidate_tree':candidate, 'patch_sha256':validated.sha256,
                    'baseline_tree':base_tree, 'writer_closure_at_monotonic':closed['confirmed_at_monotonic'],
                }) from None
        raise
    final_source_sha256 = common_checks.source_tree_sha(source)
    if final_source_sha256 != common_checks.source_tree_sha(replay_source):
        raise ValueError('Physical candidate and clean replay differ at seal')
    remaining(deadline)
    pending.rename(out / 'candidate.patch')
    receipt = {'status': 'SEALED' if validated.raw else 'EMPTY_PATCH', 'selection': 'CURRENT_AFTER_WRITER_CLOSURE',
               'baseline_tree': base_tree, 'before_cleanup_tree': before, 'candidate_tree': candidate,
               'replay_tree': replayed_tree, 'paths': validated.changed_paths, 'patch_sha256': validated.sha256,
               'final_source_sha256': final_source_sha256,
               'patch_bytes': len(validated.raw), 'sealed_at_monotonic': time.monotonic(),
               'writer_closure_at_monotonic': closed['confirmed_at_monotonic'], 'behavior_scoring': 'NOT_RUN'}
    if scratch is not None:
        receipt['quarantined_scratch'] = scratch
    write_json(out / 'delivery.json', receipt)
    return receipt


def public_requirements(directory, manifest, task, *, preserve_file_bytes=False):
    name = task.get('requirement_file', 'task.yaml')
    path = checked_public_file(directory, manifest, name)
    raw = path.read_bytes()
    if 'requirement_file' in task:
        value = raw.decode('utf-8') if preserve_file_bytes else path.read_text()
    else:
        document = yaml.safe_load(raw)
        value = document.get('requirement') if isinstance(document, dict) else None
        if value != task.get('requirement'):
            raise ValueError('Inline public requirement differs from the verified task')
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Public execution requires a declared public requirement')
    return name, value, raw


def published_task_inputs(directory, manifest, task, route, case_id=None):
    """Bind the existing public runner to the exact offline scenario and task."""
    if task.get('public_self_check_runner'):
        raise ValueError('The shared generic route cannot substitute a dedicated public runner')
    environment_declared = (task.get('execution_config') or task.get('environment_file')
                            or task.get('execution_contract') or 'environment.json')
    if environment_declared != 'environment.json':
        raise ValueError('Shared public runner requires its declared environment.json')
    environment = checked_public_file(directory, manifest, 'environment.json')
    from contractedge.execution.published_build_compat import legacy_build
    inputs = legacy_build(case_id, json.loads(environment.read_bytes()), environment)
    helm = route['kind'] == published_helm.ROUTE
    if (file_sha(environment) != route['environment_sha256']
            or inputs.get('schema_version') != 'contractedge.public_execution.v1'
            or inputs.get('network') != 'none'
            or (route['scenario'] != published_helm.SUITE if helm else
                [s['name'] for s in inputs.get('scenarios', [])] != [route['scenario']])):
        raise ValueError('Shared public execution requires the exact published offline scenario')
    if helm:
        published_helm.validate(inputs)
        if editable_policy(task, inputs)['allowed_paths'] != manifest['patch_paths']:
            raise ValueError('Published Helm edit policy differs')
    requirement_file, requirement, raw = public_requirements(directory, manifest, task, preserve_file_bytes=True)
    return requirement_file, requirement, raw, environment, inputs


def run(args):
    started = time.monotonic()
    if str(minisweagent.__version__) != '1.17.5':
        raise ValueError('The formal Live entry requires mini-swe-agent 1.17.5')
    profile = load_profile(args.profile)
    if 'scratch_root' in profile:
        frozen_scratch.bind(profile['scratch_root'])
    out, tools, public = args.out.resolve(), args.tools.resolve(strict=True), args.public.resolve(strict=True)
    if 'scratch_root' in profile and any(Path(profile['scratch_root']).is_relative_to(path) for path in (tools, public)):
        raise ValueError('Frozen scratch must be separate from public data and tools')
    if any(out.is_relative_to(root) for root in (tools, public, Path(__file__).resolve().parents[5])):
        raise ValueError('The output must be outside tools, data and the system worktree')
    if file_sha(args.live_yaml) != profile['live_yaml_sha256'] or tool_identity(tools) != profile['tools_sha256']:
        raise ValueError('Live template or public tools differ from the frozen profile')
    round_digest = getattr(args, 'ordered_round_sha256', None)
    unit_digest = getattr(args, 'ordered_unit_sha256', None)
    marker = profile.get('round_unit')
    if marker is not None:
        from contractedge.execution.process_receipt import process_identity
        sys.path.insert(0, str(Path(__file__).resolve().parents[4]/'release'))
        from round_guard import require_active_claim, verify
        plan = json.loads((out.parent/'freeze.json').read_bytes())
        slot = f"{profile['case']['id']}.{profile['fusion_pair']['arm']}"
        if not round_digest or not unit_digest or plan.get('round_unit') != marker or (
                Path(plan['slots'][slot]['slot']['profile']) != args.profile.resolve()
                or Path(plan['slots'][slot]['slot']['live_out']) != out):
            raise ValueError('Live controller lacks the frozen ordered unit binding')
        verify(plan, out.parent, unit_digest, round_digest, slot=slot)
        if not getattr(args, 'batch_preflight_only', False):
            require_active_claim(out.parent, unit_digest, round_digest, owner_pid=process_identity(os.getppid())['ppid'])
    elif round_digest is not None or unit_digest is not None:
        raise ValueError('Standalone Live cannot consume an ordered round binding')
    case = profile['case']
    research = profile.get('research')
    fusion = profile.get('research_fusion')
    usage_task = profile.get('m2_usage_task')
    if usage_task is not None:
        from contractedge.graph_repair.harness.common_checks import checked_asset
        usage_task = checked_asset(args.profile.resolve().parent, usage_task)
        if not isinstance(usage_task, str) or not usage_task.strip():
            raise ValueError('M2 usage task must be a nonempty string')
    modules, helm = getattr(args, 'check_modules', None), getattr(args, 'check_helm', None)
    if research is None and (modules is not None or helm is not None):
        raise ValueError('Check assets require an opt-in research profile')
    row, directory, task, manifest = public_task(public, case['id'])
    if any(row[key] != case[key] for key in ('task_manifest_sha256', 'source_sha256')):
        raise ValueError('The public case differs from the frozen accepted identity')
    shared = profile.get('shared_public')
    public_build = published_build(profile) or (shared is not None and shared['kind'] == 'published-build')
    if public_build and (modules is not None or helm is not None):
        raise ValueError('Published build qualification uses only its registered public mounts')
    if public_build and not shared and (task.get('execution_config') != 'environment.json'
                                        or task.get('requirement_file')):
        raise ValueError('Standalone published build requires its declared inline public task')
    if shared and shared['kind'] == 'published-dedicated':
        environment_file, inputs = published_native.checked_contract(directory, manifest, task)
        runner = published_native.verify_tools(tools, task, case['id'], shared['native_tools_sha256'])
        if (file_sha(environment_file)!=shared['environment_sha256'] or runner.parts[2]!=shared['scenario']
                or profile['tools']['public_seconds'] > inputs.get('timeout_seconds', profile['tools']['public_seconds'])):
            raise ValueError('Frozen published native runtime differs')
        requirement_file, requirement, requirement_bytes = public_requirements(
            directory, manifest, task, preserve_file_bytes=True)
    elif shared or public_build:
        route = shared if shared is not None else research['m4']
        requirement_file, requirement, requirement_bytes, environment_file, inputs = published_task_inputs(
            directory, manifest, task, route, case['id'])
    else:
        requirement_file, requirement, requirement_bytes = public_requirements(directory, manifest, task)
        environment_name = task.get('environment_file') if 'requirement_file' in task else task.get('execution_config')
        if not isinstance(environment_name, str) or not environment_name:
            raise ValueError('Public task has no matching execution configuration')
        environment_file = checked_public_file(directory, manifest, environment_name)
        inputs = json.loads(environment_file.read_text())
    bridge_check = None
    if fusion and research['m4']['kind'] == bridge_checks.KIND:
        if not shared or shared['kind'] != 'published-bridge':
            raise ValueError('Registered bridge behavior checks require their published bridge route')
        if modules is not None or helm is not None or profile['tools']['public_seconds'] != inputs['timeout_seconds']:
            raise ValueError('Use the original published bridge dependency and time limits')
        bridge_check = bridge_checks.load_registration(args.profile, research['m4'], case, shared,
                                                        directory, manifest, requirement_bytes, inputs)
    if kubebuilder_product.OPTION in profile:
        kubebuilder_product.verify_assets(case['id'], case['source_sha256'], directory,
                                         manifest=case['task_manifest_sha256'])
    policy = editable_policy(task, inputs)
    if not policy['allowed_paths']:
        raise ValueError('An explicit public edit allowlist is required')

    active = variant('live-equivalent')
    m2 = profile.get('m2')
    parser_path = getattr(args, 'm2_go_parser', None)
    parser_digest = getattr(args, 'm2_go_parser_sha256', None)
    if m2 is not None:
        active = dataclasses.replace(active, **{k: v for k, v in m2.items() if k != 'limits'})
    if active.m2_retrieval:
        if parser_path is None or parser_digest is None:
            raise ValueError('M2 requires a locally built Go AST helper and its SHA-256')
        parser_path = parser_path.resolve(strict=True)
        if (parser_path.is_relative_to(out) or parser_path.is_relative_to(public)
                or parser_path.is_relative_to(tools) or not parser_path.is_file()
                or not os.access(parser_path, os.X_OK) or file_sha(parser_path) != parser_digest):
            raise ValueError('The registered M2 Go AST helper differs or is in a model-accessible path')
    elif parser_path is not None or parser_digest is not None:
        raise ValueError('M2 parser arguments require the M2-enabled profile')

    paid = profile['pricing']['usage_kind'] == 'PROVIDER_REPORTED'
    binding = None
    preflight_only = getattr(args, 'batch_preflight_only', False)
    batch_receipt = None
    from contractedge.graph_repair.harness import delivery_isolation
    round_scope = profile.get('round_unit') or {}
    ordered_round = getattr(args,'ordered_round_sha256',None)
    unit_digest = getattr(args,'ordered_unit_sha256',None)
    isolate_local = round_scope.get('delivery_policy') == delivery_isolation.POLICY
    fusion_pair = profile.get('fusion_pair')
    if preflight_only and (not ('ordinary_batch' in profile or fusion_pair) or args.authorization or args.provider_config):
        raise ValueError('Read-only batch preflight accepts a batch profile and no authorization or provider file')
    if 'ordinary_batch' in profile:
        from contractedge.graph_repair.harness import ordinary_batch
        if args.endpoint != common_paid.OFFICIAL_ENDPOINT:
            raise ValueError('The ordinary batch requires the registered official endpoint')
        verify_paid_build_inputs(profile, public, directory, manifest, inputs)
        batch_receipt = ordinary_batch.check(profile, args.profile, out, round_digest=ordered_round, unit_digest=unit_digest)
        if preflight_only or batch_receipt['status'] != 'PASS':
            print(json.dumps(batch_receipt, sort_keys=True), flush=True)
            return 0 if batch_receipt['status'] == 'PASS' else 2
    if fusion_pair:
        from contractedge.graph_repair.harness import ordinary_batch
        if (args.endpoint != common_paid.OFFICIAL_ENDPOINT
                or file_sha(public / 'manifest.jsonl') != profile['case']['public_manifest_sha256']
                or tool_identity(Path(__file__).resolve().parents[2]) != fusion_pair['implementation_sha256']):
            raise ValueError('Comparison endpoint, source implementation or dataset manifest differs')
        if shared and shared['kind']!='published-dedicated':
            verify_paid_build_inputs(profile, public, directory, manifest, inputs)
        else:
            for name in manifest['files']:
                checked_public_file(directory, manifest, name)
        batch_receipt = ordinary_batch.check(profile, args.profile, out, round_digest=ordered_round, unit_digest=unit_digest)
        if preflight_only or batch_receipt['status'] != 'PASS':
            print(json.dumps(batch_receipt, sort_keys=True), flush=True)
            return 0 if batch_receipt['status'] == 'PASS' else 2
    resource_receipt = None
    if fusion:
        from contractedge.graph_repair.harness import research_fusion
        if out.exists():
            raise FileExistsError(out)
        resource_path = confined(args.profile.resolve().parent, fusion['resources']['file'])
        budget_deadline = started + profile['budget']['wall_seconds'] - profile['budget']['finalization_seconds']
        resource_spec = research_fusion.checked_asset(args.profile.resolve().parent, fusion['resources'])
        if resource_spec.get('scratch_root') != profile.get('scratch_root'):
            raise ValueError('The research resource scratch differs from its profile')
        docker_local(budget_deadline)
        resource_receipt = research_fusion.resource_check(
            out, resource_spec,
            docker_root=research_fusion.observed_docker_root(remaining(budget_deadline)))
        if (tool_identity(Path(__file__).resolve().parents[2]) != fusion['implementation_sha256']
                or file_sha(public / 'manifest.jsonl') != profile['case']['public_manifest_sha256']):
            raise ValueError('Research fusion implementation or dataset manifest differs')
    if paid:
        assets = {'public': str(public), 'tools': str(tools),
                  'template': str(args.live_yaml.resolve(strict=True)),
                  'modules': str(modules.resolve(strict=True)) if modules else None,
                  'helm': str(helm.resolve(strict=True)) if helm else None}
        if active.m2_retrieval:
            assets['m2_go_parser'] = str(parser_path)
        if 'supplied_source' in profile:
            assets['supplied_source'] = str(confined(args.profile.resolve().parent, profile['supplied_source']['file']))
        if fusion_pair:
            assets['fusion_pair'] = str(confined(args.profile.resolve().parent, fusion_pair['manifest']))
        if fusion:
            assets['research_resources'] = str(resource_path)
            assets['m1_packet'] = str(confined(args.profile.resolve().parent, research['m1']['file']))
        binding = common_paid.bind(args, profile, out, assets)
        if public_build and batch_receipt is None:
            verify_paid_build_inputs(profile, public, directory, manifest, inputs)
    elif getattr(args, 'authorization', None) or getattr(args, 'provider_config', None):
        raise ValueError('A synthetic Live run cannot consume a real provider registration or authorization')

    end = started + profile['budget']['wall_seconds']
    action_end = end - profile['budget']['finalization_seconds']
    common_paid.claim_run(out, binding)
    if resource_receipt is not None:
        write_json(out / 'research_resource_preflight.json', resource_receipt)
    if batch_receipt is not None:
        common_paid.durable_json(out / 'batch_preflight.json', batch_receipt)
    write_json(out / 'identity.json', {
        'profile': profile, 'profile_sha256': file_sha(args.profile), 'runtime_case': row,
        'public_file_sha256': manifest['file_sha256'], 'edit_policy': policy,
        'python': sys.executable, 'mini_swe_agent': str(minisweagent.__version__), 'imports': {
            mod.__name__: {'path': mod.__file__, 'sha256': file_sha(Path(mod.__file__))}
            for mod in (minisweagent, agent, common_model, common_runtime, sys.modules[__name__])
        },
        'started_monotonic': started, 'action_deadline_monotonic': action_end, 'final_deadline_monotonic': end,
        'usage_kind': profile['pricing']['usage_kind'],
        'provider_endpoint': args.endpoint if paid else None,
        'real_provider_usage': 'PER_ATTEMPT' if paid else None,
        'real_billing': None, 'cache_attribution': None,
        'variant': active.to_json(),
        **({'m2_runtime': {'module': live_source.__file__, 'module_sha256': file_sha(Path(live_source.__file__)),
                          'go_parser': str(parser_path), 'go_parser_sha256': parser_digest}}
           if active.m2_retrieval else {}),
        'method_assets': ('PUBLISHED_PUBLIC_BUILD' if public_build
                          else 'OFFLINE_PREGENERATED' if research else 'DISABLED'),
        'edit_interface': 'STRICT_LITERAL_C' if fusion else 'NATIVE_LIVE_SHELL',
        **({'public_bridge_pair': {'arm': fusion_pair['arm'],
                                  'enabled': bridge_checks.arm_identity(fusion_pair['arm']) is not None,
                                  **bridge_checks.pair_identity(batch_receipt.get('public_bridge_basis_policy'))}}
           if fusion_pair and fusion_pair['arm'] in bridge_checks.ARMS and post_edit_public_pair.policy_for(profile) is None else {}),
    })
    workspace = out / 'candidate'
    runner = BenchmarkPublicRunner(public, tools, lock_root=out / 'public-lock',
                                               timeout_seconds=remaining(action_end))
    run_status = 'INFRA_ERROR'
    detail = None
    delivery = {'status': 'UNCONFIRMED'}
    env = model = None
    prepared = None
    safe_to_deliver = False
    try:
        docker_local(action_end)
        prepared = runner.prepare(case['id'], workspace, out / 'prepare')
        source, inputs_path = Path(prepared['source_root']), Path(prepared['inputs_root'])
        if (git(source, action_end, 'rev-list', '--count', '--all').strip() != b'1'
                or git(source, action_end, 'remote').strip()
                or git(source, action_end, 'fsck', '--full', '--no-reflogs', '--unreachable').strip()):
            raise ValueError('Broken Git custody check failed')
        prepared_requirement = inputs_path / requirement_file
        if (prepared_requirement.read_bytes() != requirement_bytes if shared or public_build or 'requirement_file' not in task
                else prepared_requirement.read_text() != requirement):
            raise ValueError('Prepared task differs from the verified public requirement')
        copied_environment = inputs_path / environment_file.relative_to(directory)
        if file_sha(copied_environment) != file_sha(environment_file):
            raise ValueError('Prepared public environment differs from the verified execution contract')
        config = agent_config(args.live_yaml.read_text(), active, formal_live=True,
                              prefer_m2=profile.get('m2_prefer', False), published_build_only=public_build,
                              keep_live_tools=public_build and rerun_standard.enabled(profile))
        fields = {f.name for f in dataclasses.fields(AgentConfig)}
        settings = {k: v for k, v in config['agent'].items() if k in fields}
        settings.update(step_limit=0, cost_limit=0)
        recovery_task = requirement if profile.get(investigation.FIELD) in investigation.RECOVERIES else None
        checks = None
        if public_build:
            from contractedge.graph_repair.harness.common_checks import PublishedBuildChecks
            if file_sha(copied_environment) != route['environment_sha256']:
                raise ValueError('Prepared public environment differs from the frozen contract')
            checks = PublishedBuildChecks(source=source, workspace=workspace, out=out, runner=runner,
                                          environment=copied_environment,
                                          environment_sha256=route['environment_sha256'], scenario=route['scenario'],
                                          bind_receipts=post_edit_public_pair.policy_for(profile) in post_edit_public_pair.PRODUCT_POLICIES)
        if shared and not public_build:
            label = 'runner' if shared['kind']=='published-dedicated' else 'bridge'
            requirement_note = (f'\n\nFor the registered public {label}, issue standalone `ce-public`. '
                                'Its observations describe the published scenario only.')
            requirement_note += public_dependency_note(profile, inputs)
        else:
            requirement_note = ''
        if fusion:
            from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
            settings = research_fusion.prompt_settings(settings, policy, active=active)
            settings['action_observation_template'] += OBSERVATION_TEMPLATE
        feedback = None
        initial_retrieval = profile.get('initial_retrieval', False)
        if fusion:
            model = common_model.LiveModel(profile, args.endpoint, out, action_end, binding=binding)
            handoff, mechanical = research_fusion.m1_handoff(model, args.profile.resolve().parent, research['m1'],
                                                             source, requirement, requirement_file, out)
            if kubebuilder_product.OPTION in profile:
                runner.kubebuilder_product = kubebuilder_product.select(handoff, requirement)
                write_json(out / 'product_check_selection.json', {
                    'check_id': kubebuilder_product.VERSION,
                    'status': 'SELECTED' if runner.kubebuilder_product else 'ABSTAINED',
                    'reason': ('VERIFIED_PUBLIC_M1_CITATIONS' if runner.kubebuilder_product
                               else 'MISSING_VERIFIED_PUBLIC_M1_CITATIONS'),
                })
                if not runner.kubebuilder_product:
                    requirement_note += '\n\nRegistered chart observation abstained: required public citations were not verified.'
            if field_observation.OPTION in profile:
                if checks is None:
                    raise ValueError('Field observations require an active public build')
                checks.fields = field_observation.select(profile, handoff, requirement)
                if checks.fields:
                    # Called only on a change, after the Live agent has been initialized.
                    checks.field_budget = lambda: (*investigation.budget_before_observation(
                                                       model, investigation.conversation(live, profile)),
                                                   model.deadline - time.monotonic())
                write_json(out / 'public-field-selection.json', {
                    'version': profile[field_observation.OPTION],
                    'status': 'SELECTED' if checks.fields else 'ABSTAINED',
                    'reason': ('VERIFIED_PUBLIC_M1_CITATION' if checks.fields else 'MISSING_PUBLIC_M1_CITATION'),
                    'case': profile['case']['id'], 'program_sha256': checks.fields.digest if checks.fields else None,
                })
            if checks is not None:
                requirement_note += checks.task('', policy)
            checks = research_fusion.FusedChecks(args.profile.resolve(), research, handoff, source, modules, helm, out,
                                                published_build=checks, bridge_check=bridge_check,
                                                public_runner=runner, workspace=workspace,
                                                tools_sha=profile['tools_sha256'],
                                                observation_limit=inputs.get('max_observation_bytes'),
                                                mechanical=mechanical,
                                                product_selected=runner.kubebuilder_product)
            if not checks.calibrate(min(action_end, time.monotonic() + profile['tools']['public_seconds'])):
                raise common_runtime.ToolStop('Public baseline calibration writer closure is unconfirmed')
            if public_feedback.FIELD in profile:
                feedback = public_feedback.Feedback(profile, handoff, requirement, out, model)
                settings['action_observation_template'] += public_feedback.NOTE_TEMPLATE
                requirement_note += feedback.guide()
            requirement = checks.task(requirement + requirement_note)
        elif public_build:
            from contractedge.graph_repair.harness.common_checks import OBSERVATION_TEMPLATE
            requirement = checks.task(requirement, policy)
            settings['action_observation_template'] += OBSERVATION_TEMPLATE
        elif shared:
            requirement += requirement_note
        elif research:
            from contractedge.graph_repair.harness.common_checks import CandidateChecks, OBSERVATION_TEMPLATE
            checks = CandidateChecks(args.profile, research, source=source,
                                     modules=modules, helm=helm, out=out)
            if usage_task is None:
                context_ref = profile.get('supplied_source')
                requirement = checks.task(requirement,
                    disclose_check=paid or context_ref is not None or initial_retrieval)
                note = m2_prompt.LIVE_RESEARCH_ENVIRONMENT
                if initial_retrieval:
                    note += m2_prompt.INITIAL_RETRIEVAL
                settings['instance_template'] = settings['instance_template'].replace(END, note + END, 1)
            else:
                requirement = usage_task
                note = m2_prompt.live_prompt_section(active)
                settings['instance_template'] = (
                    '{{task}}\n\n'
                    'Bash starts in /testbed. The source is read-only and the Shell has no network. '
                    'This diagnostic needs no builds or checks. Finish with one fenced Bash action '
                    'that prints COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT on the first line and '
                    'your sourced answer on subsequent lines.\n\n'
                    '{% raw %}' + note + '{% endraw %}'
                )
            settings['action_observation_template'] += OBSERVATION_TEMPLATE
        settings['action_observation_template'] = common_runtime.public_execution_template(
            settings['action_observation_template'], profile)
        window = investigation.FIELD in profile
        scratch = None
        if window:
            version = profile[investigation.FIELD]
            if version in investigation.ADAPTIVE_VERSIONS:
                if version in investigation.GROUNDED_VERSIONS:
                    from contractedge.graph_repair.harness import public_context
                    section, receipt = public_context.build(recovery_task, inputs_path, source, policy)
                    requirement += section
                    if (version in investigation.REVIEW_VERSIONS and rerun_standard.enabled(profile)
                            and common_runtime.shell_environment(profile['tools'], profile['method_image'])):
                        from contractedge.graph_repair.harness import scratch_go
                        scratch = scratch_go.plan(inputs_path)
                        if scratch:
                            requirement += scratch_go.GUIDE
                            receipt['scratch_go'] = {'archives': scratch['archives'], 'extra_sums': len(scratch['sums'])}
                    write_json(out / 'public-context.json', receipt)
                requirement += (investigation.GROUNDED_GUIDE if version in investigation.GROUNDED_VERSIONS
                                else investigation.ADAPTIVE_GUIDE)
                # Avoid repeating the same generic advice after every tool action.
                settings['action_observation_template'] = settings['action_observation_template'].replace(
                    'Use this observation to check your repair hypothesis or refine the permitted implementation.', '')
            else:
                requirement += investigation.EFFICIENT_GUIDE if version == investigation.EFFICIENT else investigation.GUIDE
            settings['action_observation_template'] += investigation.NOTE_TEMPLATE
        source_reader = None
        if active.m2_retrieval:
            initial_tree = git(source, action_end, 'ls-tree', '-r', '-z', prepared['baseline_commit'])
            inventory = tuple(live_source.tracked_regular_paths(initial_tree))
            if 'supplied_source' in profile:
                from contractedge.graph_repair.harness import supplied_source
                requirement += supplied_source.render(args.profile.resolve().parent, profile['supplied_source'],
                    source, inventory, archive_sha256=case['source_sha256'], source_sha256=checks.previous_source)
            source_reader = live_source.LiveSource(source, inventory, m2['limits'],
                                                   go_parser=parser_path, dedupe=active.m2_dedupe, range_hint=window)
        if model is None:
            model = common_model.LiveModel(profile, args.endpoint, out, action_end, binding=binding)
        env = common_runtime.CommonEnvironment(
            image=profile['method_image'], source=source, inputs=inputs_path, runner=runner,
            workspace=workspace, out=out, shell_env=config['config']['environment']['env'],
            profile=profile, action_deadline=action_end, final_deadline=end, candidate_checks=checks, source_reader=source_reader,
            source_writable=usage_task is None and not fusion, literal_policy=policy if fusion else None,
            recovery_task=recovery_task,
        )
        env.public_feedback = feedback
        if scratch:
            scratch_go.install(scratch, env.cache_root)
            env.submit_review.hint = scratch_go.REVIEW
        platform_info = env.start()
        live = agent.ContractGraphAgent(model, env, ce_variant=active, ce_state=out / 'agent-state',
            ce_initial_retrieval=initial_retrieval, **settings)
        if window:
            env.investigation_budget = lambda: investigation.budget_before_observation(
                model, investigation.conversation(live, profile))
            model.measured_density = version == investigation.MEASURED
            if version in investigation.EVIDENCE_VERSIONS:
                env.recovery.usage = lambda: investigation.usage_pressure(model)
        post_edit_public = None
        if profile.get(post_edit_public_pair.OPTION) in post_edit_public_pair.AUTOMATIC_POLICIES:
            from contractedge.graph_repair.harness.post_edit_public import PostEditPublic

            def automatic_resources():
                observed = research_fusion.observed_docker_root(remaining(action_end))
                receipt = research_fusion.resource_check(out, resource_spec, docker_root=observed)
                for device, row in receipt['by_device'].items():
                    row['backing_store'] = frozen_scratch.backing_store(device, row['required']['bytes'])
                return receipt

            post_edit_public = PostEditPublic(env, model, profile, automatic_resources, live.quote_automatic_public)
            env.post_edit_public = post_edit_public
        try:
            run_status, detail = live.run(requirement, **platform_info)
            safe_to_deliver = run_status in {'Submitted', 'BudgetStop', 'ProviderStop', 'ToolStop'}
        finally:
            write_json(out / 'trajectory.json', live.messages)
            if post_edit_public is not None:
                post_edit_public.delivery()
    except (common_model.BudgetStop, common_model.ProviderStop) as exc:
        run_status, detail = type(exc).__name__, str(exc)
    except Exception as exc:
        detail = f'{type(exc).__name__}: {exc}'
        safe_to_deliver = False
    finally:
        if paid:
            common_paid.durable_json(out / 'generation_closed.json', {
                'closed':True, 'model_calls':model.n_calls if model else 0,
                'transport_entries':model.provider.entered if model else 0,
                'run_status':run_status,'closed_at_monotonic':time.monotonic()})
        if env is not None:
            try:
                closed = env.stop()
            except Exception as exc:
                delivery['error'] = f'WRITER_CLOSURE_UNCONFIRMED: {type(exc).__name__}: {exc}'
            else:
                if safe_to_deliver:
                    try:
                        seal_options = {'isolate_local': True} if isolate_local else {}
                        if rerun_standard.enabled(profile):
                            seal_options['shared_objects'] = True
                        delivery = seal(out, runner, prepared, workspace, tools, policy, end, closed, **seal_options)
                    except LocalDeliveryFailure as exc:
                        delivery.update(error=str(exc), local_failure=exc.witness)
                    except Exception as exc:
                        delivery['error'] = f'{type(exc).__name__}: {exc}'
        write_json(out / 'result.json', {'run_status': run_status, 'detail': detail, 'delivery': delivery,
                                        'elapsed_seconds': time.monotonic() - started,
                                        'local_accounting': model.money.summary() if model and not paid else None,
                                        'provider_accounting': model.money.summary() if model and paid else None,
                                        'real_provider_called': bool(paid and model and model.provider.entered)})
    return 0 if delivery['status'] in {'SEALED', 'EMPTY_PATCH'} else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'tools', 'live-yaml', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--check-modules', type=Path)
    parser.add_argument('--m2-go-parser', type=Path)
    parser.add_argument('--m2-go-parser-sha256')
    parser.add_argument('--check-helm', type=Path)
    parser.add_argument('--authorization', type=Path)
    parser.add_argument('--provider-config', type=Path)
    parser.add_argument('--batch-preflight-only', action='store_true')
    parser.add_argument('--ordered-round-sha256')
    parser.add_argument('--ordered-unit-sha256')
    # The published setup and export commands invoke Git themselves.
    for key in list(os.environ):
        if key.startswith('GIT_'):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1', GIT_OPTIONAL_LOCKS='0')
    return run(parser.parse_args(argv))


if __name__ == '__main__':
    raise SystemExit(main())
