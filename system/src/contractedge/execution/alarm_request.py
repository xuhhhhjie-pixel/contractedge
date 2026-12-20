"""MetricAlarm adapter. Only the final tag map on the named, in-memory alarm is asserted."""
import json
from hashlib import sha256

CASE = 'R4-ACK-CLOUDWATCH-2985'
SCENARIO = 'public-package-check'
SOURCE = '4099dc909bea05ad42142b4b927529bd968933d2120b5c966ff99e556527627a'
MANIFEST = '0335444f98fbd473b5862fd293982ca81637132cffc2d8cff46918da1daa9951'
ENVIRONMENT = '4b97f0c23ec7e805f48c16c14a02022a3ba36e16dca31dc6f40236e106a6b905'
REQUIREMENT = '122d994badd5ba816a9cfd769ef57bad24da09f8af5f6047d03234e00c413afe'
SECONDS = 900
ANCHORS = ('tags', 'Tag additions', 'tag keys')
PACKAGE = 'pkg/resource/metric_alarm'
VIRTUAL = PACKAGE + '/zz_contractedge_request_delta_test.go'
IDENTITY = 'alarm-existing-tag-update-v1'
BOUNDARY = ('Local existing-alarm tag state after production SDK read and tag-delta update. '
            'Simulated external state only; no cloud service or full reconciliation.')
BASE = {'owner': 'platform', 'stage': 'dev'}
MODES = {
    'add': (BASE, {**BASE, 'tier': 'service'}),
    'change': (BASE, {**BASE, 'stage': 'prod'}),
    'remove': (BASE, {'owner': 'platform'}),
    'unchanged': (BASE, BASE),
    'remove_all': (BASE, {}),
    'mixed': (BASE, {'stage': 'prod', 'tier': 'api'}),
}
INPUTS = [{'id': key, 'current': old, 'desired': new} for key, (old, new) in MODES.items()]
PROGRAM = r'''package metric_alarm

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"testing"

	svc "github.com/aws-controllers-k8s/cloudwatch-controller/apis/v1alpha1"
	ackv1alpha1 "github.com/aws-controllers-k8s/runtime/apis/core/v1alpha1"
	ackmetrics "github.com/aws-controllers-k8s/runtime/pkg/metrics"
	"github.com/aws/aws-sdk-go-v2/aws"
	cloud "github.com/aws/aws-sdk-go-v2/service/cloudwatch"
	types "github.com/aws/aws-sdk-go-v2/service/cloudwatch/types"
	"github.com/aws/smithy-go/middleware"
)

const sampleName = "offline-alarm"
const sampleARN = "arn:aws:cloudwatch:us-east-1:111122223333:alarm:offline-alarm"

func ceTags(values map[string]string) []*svc.Tag {
	result := make([]*svc.Tag, 0, len(values))
	for _, k := range slices.Sorted(maps.Keys(values)) {
		result = append(result, &svc.Tag{Key: aws.String(k), Value: aws.String(values[k])})
	}
	return result
}

func TestContractEdgeRequestDelta(t *testing.T) {
	var tests []struct {
		ID               string
		Current, Desired map[string]string
	}
	if err := json.Unmarshal([]byte(__INPUTS__), &tests); err != nil {
		t.Fatal(err)
	}
	var observations []map[string]any
	for _, item := range tests {
		// An existing alarm. A PutMetricAlarm call alone leaves its tags intact.
		actual := maps.Clone(item.Current)
		accept := func(p *string) bool { return aws.ToString(p) == sampleARN }
		apply := func(ctx context.Context, in middleware.InitializeInput, next middleware.InitializeHandler) (middleware.InitializeOutput, middleware.Metadata, error) {
			var result interface{}
			switch q := in.Parameters.(type) {
			case *cloud.DescribeAlarmsInput:
				result = &cloud.DescribeAlarmsOutput{MetricAlarms: []types.MetricAlarm{{AlarmName: aws.String(sampleName), AlarmArn: aws.String(sampleARN)}}}
			case *cloud.ListTagsForResourceInput:
				if !accept(q.ResourceARN) {
					result = &cloud.ListTagsForResourceOutput{}
					break
				}
				out := &cloud.ListTagsForResourceOutput{}
				for _, key := range slices.Sorted(maps.Keys(actual)) {
					out.Tags = append(out.Tags, types.Tag{Key: aws.String(key), Value: aws.String(actual[key])})
				}
				result = out
			case *cloud.PutMetricAlarmInput:
				result = &cloud.PutMetricAlarmOutput{}
			case *cloud.TagResourceInput:
				if !accept(q.ResourceARN) {
					result = &cloud.TagResourceOutput{}
					break
				}
				for _, v := range q.Tags {
					actual[aws.ToString(v.Key)] = aws.ToString(v.Value)
				}
				result = &cloud.TagResourceOutput{}
			case *cloud.UntagResourceInput:
				if !accept(q.ResourceARN) {
					result = &cloud.UntagResourceOutput{}
					break
				}
				for _, k := range q.TagKeys {
					delete(actual, k)
				}
				result = &cloud.UntagResourceOutput{}
			default:
				return middleware.InitializeOutput{}, middleware.Metadata{}, fmt.Errorf("unexpected public SDK call %T", q)
			}
			return middleware.InitializeOutput{Result: result}, middleware.Metadata{}, nil
		}
		client := cloud.New(cloud.Options{Region: "us-east-1", Credentials: aws.AnonymousCredentials{}, APIOptions: []func(*middleware.Stack) error{
			func(s *middleware.Stack) error {
				return s.Initialize.Add(middleware.InitializeMiddlewareFunc("offline-observation", apply), middleware.Before)
			},
		}})
		rm := &resourceManager{awsRegion: ackv1alpha1.AWSRegion("us-east-1"), awsPartition: ackv1alpha1.AWSPartition("aws"), awsAccountID: ackv1alpha1.AWSAccountID("111122223333"), metrics: ackmetrics.NewMetrics("ce_diagnostic"), sdkapi: client}
		want := &resource{ko: &svc.MetricAlarm{Spec: svc.MetricAlarmSpec{Name: aws.String(sampleName), Tags: ceTags(item.Desired)}}}
		ctx := context.Background()
		observed, err := rm.sdkFind(ctx, want)
		if err != nil {
			t.Fatal(err)
		}
		mirrorAWSTags(want, observed)
		fromRead, _ := convertToOrderedACKTags(observed.ko.Spec.Tags)
		delta := newResourceDelta(want, observed)
		observedChange := delta.DifferentAt("Spec.Tags")
		// This is a tag-only decision simulation, not the whole reconciler.
		if observedChange {
			_, err = rm.sdkUpdate(ctx, want, observed, delta)
			if err != nil {
				t.Fatal(err)
			}
		}

		observations = append(observations, map[string]any{
			"id": item.ID, "external": actual, "read_matched": maps.Equal(fromRead, item.Current), "tag_delta": observedChange,
		})
	}
	body, err := json.Marshal(observations)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("CE_REQUEST_CAPTURE %s\n", body)
}
'''.replace('__INPUTS__', json.dumps(json.dumps(INPUTS, separators=(',', ':'))))
PROGRAM_SHA = sha256(PROGRAM.encode()).hexdigest()


def compare(rows):
    """Check full state, including deletions. Read data and tag delta are context, not extra requirements."""
    if not isinstance(rows, list) or len(rows) != len(MODES):
        raise ValueError('Incomplete tag observations')
    allowed = {key for pair in MODES.values() for state in pair for key in state}
    values = {v for pair in MODES.values() for state in pair for v in state.values()}
    checks = []
    for row, (key, (before, desired)) in zip(rows, MODES.items()):
        if (not isinstance(row, dict) or set(row) != {'id', 'external', 'read_matched', 'tag_delta'}
                or row['id'] != key or type(row['read_matched']) is not bool
                or type(row['tag_delta']) is not bool or not isinstance(row['external'], dict)
                or any(k not in allowed or type(v) is not str or v not in values
                       for k, v in row['external'].items())):
            raise ValueError('Invalid or unexpected tag observations')
        checks.append({'id': key, 'status': 'PASS' if row['external'] == desired else 'FAIL',
                       'expected': {'external': desired},
                       'observed': {k: row[k] for k in ('external', 'read_matched', 'tag_delta')}})
    return checks
