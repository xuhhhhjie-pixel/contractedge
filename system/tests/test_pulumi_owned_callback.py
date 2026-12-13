from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from pulumi_owned_callback import NATIVE, TRANSPORT, bound_role, callback
from pulumi_runtime_ownership import digest


@pytest.fixture
def fixture(tmp_path):
    assets=tmp_path/"assets"
    assets.mkdir()
    evidence=tmp_path/"run"
    evidence.mkdir()
    for directory in ("prepared-gomod", "public-bridge", "prepared-chart", "private-oracle"):
        (assets/directory).mkdir()
    (evidence/"source/.contractedge-deps").mkdir(parents=True)
    (evidence/"runtime").mkdir()
    for path in (assets/"entrypoint-output-transfer-v1.sh", evidence/"candidate.patch",
                 evidence/"observation.json"):
        path.write_text(path.name)
    images={role: {"original_image": role+":local",
                   "image_ref": role+"@sha256:"+digit*64, "image_id": "sha256:"+digit*64}
            for role,digit in (("candidate","1"),("oracle","2"))}
    return (tmp_path,assets,evidence,{"patch_sha256":digest(evidence/"candidate.patch"),
            "shim_sha256":digest(assets/"entrypoint-output-transfer-v1.sh"),"images":images})


def argv(fixture,role):
    _,assets,evidence,scope=fixture
    image=scope["images"][role]
    route=bound_role(role,assets,evidence,image)
    name="ce-pulumi4426-v3-"+"a"*16+("-oracle" if role=="oracle" else "")
    flags=[]
    for arg in route["flags"]:
        if arg=="<runtime-name>":
            flags.append(name)
        elif arg.startswith("<source>:"):
            target,mode=arg.split(":",2)[1:]
            if target==TRANSPORT:
                flags.pop()
            else:
                flags.append(route["mounts"][target]["source"]+":"+target+":"+mode)
        else:
            flags.append(arg)
    return ["docker","run",*flags,image["original_image"],
            *route["command"]]


def raw_command(fixture,role):
    result=argv(fixture,role)
    if role=="candidate":
        result[-1]=NATIVE
    return result


def absent(*args):
    return CompletedProcess(args,1,"",f"Error: No such container: {args[-1]}")


def invoke(fixture,role,runner):
    _,_,root,_=fixture
    return runner(raw_command(fixture,role),root/(role+".stdout"),root/(role+".stderr"),
                  5100 if role=="candidate" else 60,root,role)


def test_transport_and_both_native_stages_close(fixture):
    root,assets,evidence,scope=fixture
    def execute(args,**options):
        marker=Path(args[args.index("--cidfile")+1])
        marker.write_text(("1" if options["timeout"]==5100 else "2")*64)
        return CompletedProcess(args,0)
    runner=callback(root,assets,scope,execute=execute,inspect=absent)
    assert invoke(fixture,"candidate",runner)==0
    assert invoke(fixture,"oracle",runner)==0
    assert all((evidence/(role+"-execution.json")).exists() for role in ("candidate","oracle"))


@pytest.mark.parametrize("interruption",["timeout","missing-cid","parent-signal"])
def test_incomplete_or_interrupted_result_uses_bound_closure(fixture,interruption):
    root,assets,evidence,scope=fixture
    def execute(args,**options):
        if interruption!="missing-cid":
            Path(args[args.index("--cidfile")+1]).write_text("3"*64)
        if interruption=="timeout":
            raise TimeoutExpired(args,5100)
        if interruption=="parent-signal":
            raise KeyboardInterrupt
        return CompletedProcess(args,125)
    runner=callback(root,assets,scope,execute=execute,inspect=absent)
    if interruption=="timeout":
        assert invoke(fixture,"candidate",runner)==124
    elif interruption=="parent-signal":
        with pytest.raises(KeyboardInterrupt):
            invoke(fixture,"candidate",runner)
        assert not (evidence/"candidate-execution.json").exists()
    else:
        with pytest.raises(ValueError,match="LAUNCH_NOT_PROVEN"):
            invoke(fixture,"candidate",runner)
    assert (evidence/"candidate-cleanup.json").is_file()
