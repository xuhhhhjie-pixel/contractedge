"""Lightweight integration tests. No Docker, model, administrator bundle, or real patch."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import r5_managed_release as entry
import r5_runtime as rt
from native_release_score import interpret


@pytest.mark.parametrize("kind,status", [(k, s) for k in entry.EXITS for s in entry.EXITS[k]])
def test_generic_result_contract_is_lossless(kind, status):
    fields = dict(case="a", patch="b", broken="c", adapter="d")
    contract = entry.result_contract(kind)
    code = entry.EXITS[kind][status]
    data = {k: fields[v] for k, v in contract["bindings"].items()}
    data.update(schema_version=entry.SCHEMA, status=status, passed=status=="PASS", reason_code="R5_"+status)
    result, _ = interpret(data, contract, identities=fields, returncode=code)
    assert result["status"] == status
    for changed in [dict(data, passed=not data["passed"]), dict(data, reason_code=""),
                    dict(data, patch_sha256="e"), dict(data, case_id="f"), dict(data, adapter_sha256="g")]:
        with pytest.raises(ValueError):
            interpret(changed, contract, identities=fields, returncode=code)
    with pytest.raises(ValueError):
        interpret(data, contract, identities=fields, returncode=code+1)


@pytest.mark.parametrize("case", [rt.ISTIO, rt.ALLOY])
@pytest.mark.parametrize("phase", ["candidate","evaluator"])
def test_file_isolation_and_mount_ownership(tmp_path, case, phase):
    work=tmp_path/"work"
    ids = {"local_id":"sha256:"+"b"*64,"reference":"base@sha256:"+"b"*64,
           "limits":{"--memory":"100","--cpus":"1","--pids-limit":"2"}}
    scope = dict(case_id=case, kind="file", cache=str(work/"cache"), runner_directory=str(work/"driver"),
                 stages={phase:ids})
    flags = ["run","--network","none","--cap-drop","ALL","--security-opt","no-new-privileges",
             "--rm","--read-only","--memory","100","--cpus","1","--pids-limit","2"]
    name = "ce-istio2944-eval-"+"f"*32
    if case == rt.ALLOY:
        flags += ["--label","contractedge.case="+case]
        name = "ce-alloy6818-"+("evaluator-" if phase=="evaluator" else "")+"a"*24
        flags += ["--name",name]
    elif phase == "candidate":
        name = "ce-istio2944-"+"a"*24
        flags += ["--name",name]
    if phase == "candidate":
        suffix = ["command"]
        pairs = [("scratch/src","/work/src"),("cache","/deps/gomod")]
        flags += ["--tmpfs","/tmp:rw,exec,nosuid,nodev,size="+("4096m" if case==rt.ALLOY else "2048m"),
                  "--workdir","/work/src"+("" if case==rt.ALLOY else "/pilot/pkg/kube/inject")]
    else:
        suffix=["python3","/evaluator/evaluator/verify_observation.py"]
        flags += ["--tmpfs","/tmp:rw,nosuid,nodev,size=32m"]
        pairs = [("driver/evaluator","/evaluator/evaluator"),("driver/protocol.py","/evaluator/protocol.py"),
                 ("evidence/id/observation.json","/candidate-output/observation.json"),
                 ("evidence/id/run-identity.json","/candidate-output/run-identity.json")]
    for src,dst in pairs:
        p=work/src
        p.parent.mkdir(parents=True,exist_ok=True)
        p.mkdir() if not p.suffix else p.touch()
        flags += ["--mount",f"type=bind,src={p},dst={dst},readonly"]
    flags += [ids["reference"],*suffix]
    assert rt.file_args(tmp_path,scope,flags,"f"*32)[:3] == (phase,name,None)
    for src,dst in [("none","host"),("100","101"),("readonly","writable"), ("size=","size=2")]:
        with pytest.raises(ValueError):
            rt.file_args(tmp_path,scope,[x.replace(src,dst) for x in flags],"f"*32)
    for extra in (["--rm"], ["--user","0"], ["--mount",flags[-len(suffix)-2]]):
        with pytest.raises(ValueError):
            rt.file_args(tmp_path,scope,["run",*extra,*flags[1:]],"f"*32)


@pytest.mark.parametrize("case,phase", [(c,p) for c in [rt.DIRECT,*sorted(rt.ROUTED)]
                                        for p in rt.PHASES[rt.CASES[c]]])
def test_ha_stage_binding(tmp_path, case, phase):
    scope = dict(case_id=case,kind=rt.CASES[case],stages={phase:{"reference":"sha256:"+"b"*64}})
    cid = rt.cidfile(tmp_path,scope,phase)
    root = cid.parent
    root.mkdir(parents=True)
    flags = ["run","--cidfile",str(cid),"--label","contractedge.case="+case,
             "--label","contractedge.token="+"a"*32,"--pull=never","--network=none","--cpus=2",
             "--memory=6g","--pids-limit=256","--cap-drop=ALL","--security-opt=no-new-privileges",
             "--read-only","--tmpfs","/tmp:rw,size=64m,mode=1777"]
    mounts = {"source-extract":[("/input/source.tar.gz","ro"),("/extract.py","ro"),("/source","rw")],
              "candidate-build":[("/work","rw")]}.get(phase,[("/binary","ro"),("/native","ro"),("/observer.py","ro")])
    for i,(dst,mode) in enumerate(mounts):
        path=root/str(i)
        path.mkdir()
        flags += ["-v",f"{path}:{dst}:{mode}"]
    if phase=="candidate-build":
        flags += ["-w","/work"]
    flags += [scope["stages"][phase]["reference"],"run"]
    assert rt.haproxy_args(tmp_path,scope,flags,"e"*32)[:3] == (phase,"ce-r5-"+"e"*32,"a"*32)
    for src,dst in [("network=none","network=host"),(str(cid),str(root/"other.cid")),
                    ("--cap-drop=ALL","--cap-drop=NONE"),(str(root/"0"),str(tmp_path))]:
        with pytest.raises(ValueError):
            rt.haproxy_args(tmp_path,scope,[x.replace(src,dst) for x in flags],"e"*32)


@pytest.mark.parametrize("exit_code", [1,True,127,82])
def test_invalid_patch_does_not_follow_process_success(tmp_path,exit_code):
    work=tmp_path/"work"
    work.mkdir()
    scope={"case_id":rt.ISTIO,"patch_sha256":"b"*64,"kind":"file","stages":{},
           "adapter_sha256":"c"*64,"broken_sha256":"d"*64}
    raw=dict(case_id=rt.ISTIO, patch_sha256="b"*64, status="INVALID_PATCH")
    rt.persist(work/"score.json",raw)
    with pytest.raises(ValueError):
        entry.normalize(tmp_path, {}, scope, exit_code, dict(reports=[],failures=[]))
    row=entry.normalize(tmp_path, {}, scope, 0, dict(reports=[],failures=[]))
    assert row["status"]=="INVALID_PATCH" and row["passed"] is False


@pytest.mark.parametrize("status", ["PASS","SEMANTIC_FAIL"])
def test_no_behavior_from_partial_evidence(tmp_path,status):
    work=tmp_path/"work"
    work.mkdir()
    scope={"case_id":rt.ALLOY,"patch_sha256":"b"*64,"kind":"file",
           "stages":{"candidate":{},"evaluator":{}}}
    rt.persist(work/"score.json",dict(case_id=rt.ALLOY,patch_sha256="b"*64,status=status))
    with pytest.raises(ValueError,match="Incomplete behavioral"):
        entry.normalize(tmp_path,{},scope,0,dict(reports=[],failures=[]))
    with pytest.raises(ValueError,match="Unresolved"):
        entry.normalize(tmp_path,{},scope,0,dict(reports=[],failures=["timeout"]))


@pytest.mark.parametrize("case,status,rc,ev_rc,valid", [
    (rt.ALLOY,"PASS",0,0,True),(rt.ISTIO,"PASS",0,0,True),
    (rt.ALLOY,"SEMANTIC_FAIL",0,1,True),(rt.ISTIO,"SEMANTIC_FAIL",0,1,True),
    (rt.ISTIO,"SEMANTIC_FAIL",1,1,True),(rt.ALLOY,"SEMANTIC_FAIL",1,1,False),
    (rt.ISTIO,"PASS",1,0,False),(rt.ALLOY,"PASS",0,1,False),
    (rt.ISTIO,"SEMANTIC_FAIL",0,0,False),(rt.ALLOY,"SEMANTIC_FAIL",0,0,False),
    (rt.ISTIO,"SEMANTIC_FAIL",True,1,False),
])
def test_file_behavior_uses_both_exit_codes(case,status,rc,ev_rc,valid):
    raw = dict(case_id=case,status=status,candidate_exit_code=rc,
               evaluator_exit_code=ev_rc,reason_code=entry.SEMANTIC[status])
    if valid:
        entry.validate_file_outcome(raw)
        with pytest.raises(ValueError):
            entry.validate_file_outcome(dict(raw,reason_code="OTHER"))
    else:
        with pytest.raises(ValueError):
            entry.validate_file_outcome(raw)


@pytest.mark.parametrize("status", ["PASS","SEMANTIC_FAIL","EXECUTION_FAIL"])
def test_routed_behavior_requires_bound_original(tmp_path, status):
    cid = sorted(rt.ROUTED)[0]
    work = tmp_path/"work"
    inner = work/"native/original"
    inner.mkdir(parents=True)
    (work/"runtime").mkdir()
    patch = inner/"submission.patch"
    patch.write_text("neutral local test\n")
    spec = {"supervisor_sha256":"c"*64,"native_manifest_sha256":"9"*64,"wrapper_sha256":"1"*64}
    scope = {"case_id":cid, "kind":"routed","patch_sha256":rt.digest(patch),
             "binding_sha256":"2"*64,"adapter_sha256":"3"*64, "broken_sha256":"4"*64,
             "stages":{name:{"local_id":"sha256:"+"b"*64} for name in rt.PHASES["routed"]}}
    rt.persist(work/"SCOPE.json",scope)
    reports, original_cleanup = [], []
    for j,phase in enumerate(scope["stages"]):
        token="b"*32
        owner=str(j)*32
        item=rt.register(tmp_path,phase,owner,"ce-r5-"+owner,token)
        rt.persist(work/"runtime"/(phase+".json"),item)
        container=str(j)*64
        marker=tmp_path/("owned-container-"+phase+".json")
        rt.cidfile(tmp_path,scope,phase).write_text(container)
        reports.append(dict(stage=phase,closed=True,status="ALREADY_REMOVED",
                            container_id=container,patch_sha256=scope["patch_sha256"],
                            ownership_sha256=rt.digest(marker),state=str(marker)))
        original_cleanup.append(dict(stage=phase,cid=container,token=token,case_id=cid,
                                     labels_verified=True,remove_exit=0,absent=True))
    legacy="PASS" if status=="PASS" else "SEMANTIC_FAIL"
    raw=dict(case_id=cid,status=legacy,schema_version="contractedge.case_score.v2",
             patch_sha256=scope["patch_sha256"],manifest_sha256=spec["native_manifest_sha256"],
             routing_binding=dict(wrapper_sha256=spec["wrapper_sha256"],adapter_sha256=scope["adapter_sha256"]),
             protected_integrity=True, owned_container_cleanup=original_cleanup)
    rt.persist(inner/"score.json",raw)
    outer=dict(case_id=cid, status="RUN_FAIL" if status=="EXECUTION_FAIL" else status,
               delegate_exit=entry.HA_CODES[legacy],legacy_status=legacy,
               delegate_score_sha256=rt.digest(inner/"score.json"),
               runner_sha256=spec["supervisor_sha256"],scoring_binding_sha256=scope["binding_sha256"])
    rt.persist(work/"native/score.json",outer)
    normalized=entry.normalize(tmp_path,spec,scope,int(status!="PASS"),dict(reports=reports,failures=[]))
    assert normalized["status"]==status and normalized["original_status"]==outer["status"]
    assert normalized["passed"] is (status=="PASS")
    modified = dict(outer,delegate_score_sha256="5"*64)
    with pytest.raises(ValueError):
        entry.check_ha(work,spec,scope,modified,status,reports)
    if status!="PASS":
        with pytest.raises(ValueError):
            entry.check_ha(work,spec,scope,outer,"PASS",reports)
    with pytest.raises(ValueError):
        entry.check_ha(work,spec,scope,dict(outer,scoring_binding_sha256="3"*64),status,reports)


def test_plain_file_pass_requires_original_observation_and_cache(tmp_path):
    work=tmp_path/"work"
    (work/"runtime").mkdir(parents=True)
    run_id="istio2944-"+"d"*32
    home=work/"evidence"/run_id
    home.mkdir(parents=True)
    patch=home/"candidate.patch"
    patch.write_text("test\n")
    src={"case_id":rt.ISTIO,"patch_sha256":rt.digest(patch),"source_archive_sha256":"9"*64,"adapter_sha256":"a"*64}
    stages={phase:{"local_id":"sha256:"+"3"*64} for phase in rt.PHASES["file"]}
    scope=dict(case_id=rt.ISTIO,kind="file",stages=stages,patch_sha256=src["patch_sha256"],
               runtime_images=stages,cache_sha256="7"*64,broken_sha256=src["source_archive_sha256"],
               adapter_sha256=src["adapter_sha256"])
    rt.persist(work/"SCOPE.json",scope)
    reports=[]
    for j,phase in enumerate(stages):
        owner=str(j)*32
        name="ce-istio2944-"+("a"*24 if j==0 else "eval-"+owner)
        item=rt.register(tmp_path,phase,owner,name)
        rt.persist(work/"runtime"/(phase+".json"),item)
        marker=tmp_path/("owned-container-"+phase+".json")
        container=str(j)*64
        rt.cidfile(tmp_path,scope,phase).write_text(container)
        reports.append(dict(stage=phase,closed=True,status="ALREADY_REMOVED",container_id=container,
                            patch_sha256=scope["patch_sha256"],ownership_sha256=rt.digest(marker),state=str(marker)))
    obs=home/"observation.json"
    ident=home/"run-identity.json"
    rt.persist(obs,{"synthetic":True})
    rt.persist(ident,dict(src,run_id=run_id,candidate_exit_code=0,dependency_cache_sha256=scope["cache_sha256"],
                     observation_sha256=rt.digest(obs)))
    rt.persist(work/"score.json",dict(src,status="PASS",run_id=run_id,evidence_dir=str(home),candidate_exit_code=0,
              reason_code=entry.SEMANTIC["PASS"],evaluator_exit_code=0,observation_path=str(obs),identity_path=str(ident),
              identity_sha256=rt.digest(ident),observation_sha256=rt.digest(obs)))
    outcome=entry.normalize(tmp_path,{},scope,0,dict(reports=reports,failures=[]))
    assert outcome["passed"] is True and outcome["status"]=="PASS"
    with pytest.raises(ValueError):
        entry.attest(work,dict(scope,cache_sha256="8"*64),scope["patch_sha256"])
    obs.write_text("{}")
    with pytest.raises(ValueError):
        entry.attest(work,scope,scope["patch_sha256"])


def test_missing_invocation_and_untrusted_cleanup(tmp_path,monkeypatch):
    assert rt.clean(tmp_path/"not-started")=={"failures":[],"reports":[]}
    with pytest.raises(ValueError):
        rt.clean(tmp_path/"../missing")
    path=tmp_path/"receipt"
    rt.persist(path,{"stage":"candidate"})
    with pytest.raises(FileExistsError):
        rt.persist(path,{"stage":"evaluator"})
    with pytest.raises(ValueError):
        rt.read(tmp_path/".."/tmp_path.name/"receipt")


def test_shutdown_cannot_accept_recycled_cid(tmp_path):
    work=tmp_path/"work"
    (work/"runtime").mkdir(parents=True)
    scope={"case_id":rt.ISTIO,"kind":"file","patch_sha256":"9"*64,
           "stages":{"candidate":{"local_id":"sha256:"+"b"*64}}}
    rt.persist(work/"SCOPE.json",scope)
    row=rt.register(tmp_path,"candidate","b"*32,"ce-istio2944-"+"d"*24)
    rt.persist(work/"runtime/candidate.json",row)
    marker=tmp_path/"owned-container-candidate.json"
    rt.cidfile(tmp_path,scope,"candidate").write_text("a"*64)
    report=dict(stage="candidate",closed=True,status="ALREADY_REMOVED",container_id="c"*64,
                patch_sha256=scope["patch_sha256"],ownership_sha256=rt.digest(marker),state=str(marker))
    with pytest.raises(ValueError):
        entry.verify_closure(tmp_path,scope,"INFRA_ERROR",dict(reports=[report],failures=[]))
