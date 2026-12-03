import hashlib
import json
from pathlib import Path

import pytest

from contractedge.execution import published_native as native


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_published_native_requires_exact_runner_manifest_and_case(tmp_path):
    tools = tmp_path/'tools'
    runner = tools/'public_runners'/'registered'
    runner.mkdir(parents=True)
    entry = runner/'run.py'
    entry.write_text('# inert public fixture\n')
    pin = runner/'manifest.json'
    task = {'public_self_check_runner':'tools/public_runners/registered/run.py'}
    pin.write_text(json.dumps({'entry':'run.py','case_id':'CASE','files_sha256':{'run.py':sha(entry)}}))
    approved = sha(pin)
    assert native.verify_tools(tools,task,'CASE',approved).name=='run.py'
    with pytest.raises(ValueError,match='different case'):
        native.verify_tools(tools,task,'OTHER',approved)
    entry.write_text('# Changed file\n')
    with pytest.raises(ValueError,match='bytes differ'):
        native.verify_tools(tools,task,'CASE',approved)


def test_public_native_rejects_network_and_unbound_source(tmp_path):
    task = {'public_self_check_runner':'tools/public_runners/registered/run.py'}
    path = tmp_path/'execution_contract.json'
    contract={'schema_version':'contractedge.public_special_execution_contract.v1',
              'case_id':'CASE','source_archive_sha256':'source','runtime_image':'image@sha256:'+'1'*64,
              'docker':{'network':'none','pull':'never'},'resources':{'cpus':1,'memory_bytes':1024}}
    files={'case_id':'CASE','source_sha256':'source','files':[path.name],'file_sha256':{}}

    def save(value):
        path.write_text(json.dumps(value))
        files['file_sha256'][path.name]=sha(path)

    save(contract)
    assert native.checked_contract(tmp_path,files,task)[1]==contract
    save({**contract,'network':'host'})
    with pytest.raises(ValueError,match='boundary'):
        native.checked_contract(tmp_path,files,task)
    save({**contract,'source_archive_sha256':'other'})
    with pytest.raises(ValueError,match='Broken'):
        native.checked_contract(tmp_path,files,task)
