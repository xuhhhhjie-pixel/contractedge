"""Research-only public Go field runner, dispatched by the unmodified public launcher."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from contractedge.execution import field_observation as fo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    work = args.workspace.resolve(strict=True)
    doc = json.loads((work / 'workspace.json').read_bytes())
    inputs = Path(doc['inputs_root']).resolve(strict=True)
    source = Path(doc['source_root']).resolve(strict=True)
    if (source != work / 'source' or inputs != work / 'inputs' or doc.get('public_helm_run')):
        raise ValueError('Field observations require an isolated production copy')
    binding = doc['research_field_binding']
    spec = fo.verified_spec(doc, binding['manifest'], inputs, binding['version'])
    if binding != fo.binding(spec):
        raise ValueError('Unregistered public observer identity')
    # Use only the same pinned public execution helpers as the shared build.
    sys.path.insert(0, str(fo.tool_root()))
    from scorer.executor import safe_extract_archive, run_container_bounded
    from scorer.isolation import build_candidate_docker_argv, prepare_readonly_mountpoints
    from scorer.model import Adapter

    config = json.loads((inputs / 'environment.json').read_bytes())
    image, digest = config['runtime_image'].rsplit('@', 1)
    runtime = Adapter(case_id=spec.case, patchable_paths=(), forbidden_paths=(), image=image,
                      image_digest=digest, resources=config['resources'], timeout_seconds=config['timeout_seconds'])
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='ce-public-fields-') as td:
        temp = Path(td)
        mounts = []
        for i, mount in enumerate(config['public_mounts']):
            path = (inputs / mount['archive']).resolve(strict=True)
            if not path.is_relative_to(inputs) or mount.get('writable'):
                raise ValueError('Field observations require public read-only inputs')
            extracted = safe_extract_archive(path, temp / str(i), mount['sha256'])
            mounts.append((extracted, mount['target']))
        prepare_readonly_mountpoints(source, [target for _, target in mounts])
        command = fo.augment(spec, temp / 'driver', source, mounts, config, config['scenarios'][0]['argv'])
        argv = build_candidate_docker_argv(runtime, source, command, uid=os.getuid(), gid=os.getgid(),
                                           readonly_mounts=mounts, writable_mounts=[], readonly_source=True)
        run = run_container_bounded(argv, runtime.timeout_seconds, Path.cwd(), max_stdout_bytes=8*1024*1024)
        compiler, proof = fo.collect(spec, out, run)
        (out / (spec.scenario + '.stdout')).write_text(compiler)
        (out / (spec.scenario + '.stderr')).write_text(run.stderr)
    completed = run.returncode == 0 and not run.timed_out and not run.output_limited
    result = {
        'case_id': spec.case, 'status': 'EXECUTION_PASS' if completed else 'EXECUTION_FAILED',
        'hidden_semantic_evaluation': 'NOT_RUN', 'private_materials_loaded': False,
        'scenarios': [{'scenario': spec.scenario, 'exit_code': run.returncode,
                       'elapsed_seconds': run.elapsed_seconds, 'timed_out': run.timed_out,
                       'output_limited': run.output_limited}],
        'public_fields': proof,
    }
    (out / 'public_execution.json').write_text(json.dumps(result, indent=2) + '\n')
    # Detailed observations go through the host projection, not the launcher logs.
    print(json.dumps({key: value for key, value in result.items() if key != 'public_fields'}))
    return 0 if completed else 1


if __name__ == '__main__':
    raise SystemExit(main())
