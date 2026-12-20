"""Public RDS adapter. Intercept one local request, without a real service."""
from hashlib import sha256
import json

CASE = 'R4-PROVIDER-AWS-2339'
SCENARIO = 'public-production-dbinstance-build'
SOURCE = '78118551cd2567d86b908a206069ad67b74d8f8b9ac5c07e5367fc50fe75e19c'
MANIFEST = '0667038baa42b11bd4453e425e28339d7a099db775fde8918e87b17a966bd6f7'
ENVIRONMENT = 'acc3a05f3627e8581f4fe9d4ad3f9bb3e67378e2e794f3090bde8de2d1306979'
REQUIREMENT = '9d0fa4f3ac08ed389454dfb5dd1389481e985eb68e22e40c382b3ec6aac58da7'
SECONDS = 1200
ANCHORS = ('log-export', 'requested exports')
PACKAGE = 'pkg/controller/rds/dbinstance'
VIRTUAL = PACKAGE + '/zz_contractedge_request_delta_test.go'
IDENTITY = 'rds-log-export-request-v1'
BOUNDARY = 'Offline SDK request fields in fixed public modes only. No service call or convergence observation.'
MODES = {
    'add': (['error'], ['error', 'slowquery']),
    'remove': (['error', 'general'], ['error']),
    'replace': (['error', 'general'], ['error', 'slowquery']),
    'unchanged': (['error', 'general'], ['error', 'general']),
    'reordered': (['error', 'general'], ['general', 'error']),
}
INPUTS = [{'id': key, 'current': old, 'desired': new} for key, (old, new) in MODES.items()]
PROGRAM = r'''package dbinstance

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"testing"

	"github.com/aws/aws-sdk-go/aws"
	"github.com/aws/aws-sdk-go/aws/request"
	"github.com/aws/aws-sdk-go/service/rds"
	"github.com/aws/aws-sdk-go/service/rds/rdsiface"
	svc "github.com/crossplane-contrib/provider-aws/apis/rds/v1alpha1"
)

type ceRequestObserver struct {
	rdsiface.RDSAPI
	calls   int
	request *rds.ModifyDBInstanceInput
}

func (c *ceRequestObserver) ModifyDBInstanceWithContext(_ aws.Context, in *rds.ModifyDBInstanceInput, _ ...request.Option) (*rds.ModifyDBInstanceOutput, error) {
	c.calls++
	c.request = in
	return nil, errors.New("offline observation stopped at request")
}

func TestContractEdgeRequestDelta(t *testing.T) {
	var cases []struct {
		ID               string
		Current, Desired []string
	}
	if err := json.Unmarshal([]byte(__INPUTS__), &cases); err != nil {
		t.Fatal(err)
	}
	var result []map[string]any
	for _, tc := range cases {
		sdk := &ceRequestObserver{}
		obj := &svc.DBInstance{}
		obj.Status.AtProvider.EnabledCloudwatchLogsExports = aws.StringSlice(tc.Current)
		obj.Spec.ForProvider.EnableCloudwatchLogsExports = aws.StringSlice(tc.Desired)
		client := newCustomExternal(nil, sdk)
		_, _ = client.Update(context.Background(), obj)
		if sdk.calls != 1 || sdk.request == nil {
			t.Fatal("no unique update request")
		}
		cfg := sdk.request.CloudwatchLogsExportConfiguration
		enabled, disabled := []string{}, []string{}
		if cfg != nil {
			enabled = append(enabled, aws.StringValueSlice(cfg.EnableLogTypes)...)
			disabled = append(disabled, aws.StringValueSlice(cfg.DisableLogTypes)...)
		}
		result = append(result, map[string]any{
			"id": tc.ID, "calls": sdk.calls, "present": cfg != nil,
			"enable": enabled, "disable": disabled,
		})
	}
	data, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("CE_REQUEST_CAPTURE %s\n", data)
}
'''.replace('__INPUTS__', json.dumps(json.dumps(INPUTS, separators=(',', ':'))))
PROGRAM_SHA = sha256(PROGRAM.encode()).hexdigest()


def compare(rows):
    """Reject incomplete or unexpected output. Never trust a candidate's verdict."""
    if not isinstance(rows, list) or len(rows) != len(MODES):
        raise ValueError('Incomplete request matrix')
    checks = []
    labels = {item for pair in MODES.values() for group in pair for item in group}
    for row, (key, (current, desired)) in zip(rows, MODES.items()):
        if (not isinstance(row, dict) or set(row) != {'id', 'calls', 'present', 'enable', 'disable'}
                or row['id'] != key or type(row['calls']) is not int or row['calls'] != 1
                or type(row['present']) is not bool):
            raise ValueError('No unique observation for the registered input')
        for field in ('enable', 'disable'):
            seq = row[field]
            if (not isinstance(seq, list) or len(seq) > 2 * len(labels)
                    or any(type(value) is not str or value not in labels for value in seq)):
                raise ValueError('Unrecognized or excessive request data')
        if not row['present'] and (row['enable'] or row['disable']):
            raise ValueError('Absent structure cannot contain log exports')
        expected = {'enable': sorted(set(desired) - set(current)),
                    'disable': sorted(set(current) - set(desired)),
                    'present': set(desired) != set(current)}
        actual = {field: sorted(row[field]) for field in ('enable', 'disable')}
        actual['present'] = row['present']
        checks.append({'id': key, 'status': 'PASS' if actual == expected else 'FAIL',
                       'observed': actual, 'expected': expected})
    return checks
