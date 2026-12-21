"""Read-only Go test overlays for the registered production entry points."""
import json

EXPORT_INPUTS = {
    'add': (['error'], ['error', 'slowquery']),
    'remove': (['error', 'general'], ['error']),
    'replace': (['error', 'general'], ['error', 'slowquery']),
    'unchanged': (['error', 'general'], ['error', 'general']),
    'reordered': (['error', 'general'], ['general', 'error']),
}


def _arguments():
    modes = [{'id': k, 'current': a, 'desired': b} for k, (a, b) in EXPORT_INPUTS.items()]
    return json.dumps(json.dumps(modes, separators=(',', ':')))


EXPORTS = r"""package dbinstance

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

func TestContractEdgePublicFields(t *testing.T) {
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
	fmt.Printf("CE_PUBLIC_FIELDS %s\n", data)
}
""".replace('__INPUTS__', _arguments())


_SELECTORS = r"""package controller

import (
	"encoding/json"
	"fmt"
	"testing"

	ceApplication "github.com/argoproj/argo-cd/v3/pkg/apis/application/v1alpha1"
	diff "github.com/argoproj/argo-cd/v3/util/argo/diff"
	"github.com/argoproj/argo-cd/v3/util/argo/normalizers"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
)

func TestContractEdgePublicFields(t *testing.T) {
	fixture := func(left, right, count string) *unstructured.Unstructured {
		labels := map[string]any{"zone": left, "track": right}
		return &unstructured.Unstructured{Object: map[string]any{
			"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": map[string]any{"name": "sample", "namespace": "example"},
			"spec": map[string]any{"minAvailable": count, "selector": map[string]any{"matchLabels": labels}},
		}}
	}
	rows := []map[string]any{}
	for _, tc := range []__INPUTS__ {
		var rules []ceApplication.ResourceIgnoreDifferences
		if tc.ignore != "" {
			rules = []ceApplication.ResourceIgnoreDifferences{{Group: "policy", Kind: "PodDisruptionBudget", JSONPointers: []string{"/spec/selector/matchLabels/" + tc.ignore}}}
		}
		cfg, err := diff.NewDiffConfigBuilder().WithDiffSettings(rules, nil, false, normalizers.IgnoreNormalizerOpts{}).WithNoCache().Build()
		if err != nil {
			t.Fatal(err)
		}
		c := comparisonResult{diffConfig: cfg}
		c.reconciliationResult.Live = []*unstructured.Unstructured{fixture("east", "old", "20%")}
		c.reconciliationResult.Target = []*unstructured.Unstructured{__TARGET__}
		got, err := normalizeTargetResources(&c)
		if err != nil || len(got) != 1 || got[0] == nil {
			t.Fatalf("no unique target: %v", err)
		}
		label := func(k string) string {
			v, _, _ := unstructured.NestedString(got[0].Object, "spec", "selector", "matchLabels", k)
			return v
		}
		count, _, _ := unstructured.NestedString(got[0].Object, "spec", "minAvailable")
		rows = append(rows, map[string]any{"id": tc.id, "zone": label("zone"), "track": label("track"), "minAvailable": count})
	}
	body, err := json.Marshal(rows)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("CE_PUBLIC_FIELDS %s\n", body)
}
"""

# Retain the original offline probe byte for byte. The live observation uses only
# explicit ignore rules, and varies whether the ignored field already agrees.
SELECTORS = _SELECTORS.replace(
    '__INPUTS__', 'struct{ id, ignore string }{{"ignore-zone", "zone"}, {"ignore-track", "track"}, {"no-ignore", ""}}'
).replace('__TARGET__', 'fixture("west", "new", "40%")')

LABEL_INPUTS = {
    'ignore-zone': ('zone', 'west', 'new'),
    'ignore-track': ('track', 'west', 'new'),
    'zone-equal': ('zone', 'east', 'new'),
    'track-equal': ('track', 'west', 'old'),
}
LABELS = _SELECTORS.replace(
    '__INPUTS__', 'struct{ id, ignore, zone, track string }{\n' + ''.join(
        '\t\t{' + ', '.join(json.dumps(s) for s in (name, *inputs)) + '},\n'
        for name, inputs in LABEL_INPUTS.items()) + '\t}'
).replace('__TARGET__', 'fixture(tc.zone, tc.track, "40%")')

# Both explicit pairs follow the public declared input. The unset branch exercises
# the production default constructor on the same one-span input.
COMPLETED_BLOCKS = r"""package livestore

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"testing"
	"time"

	"github.com/go-kit/log"
	"github.com/grafana/dskit/kv/consul"
	"github.com/grafana/dskit/ring"
	"github.com/grafana/tempo/modules/overrides"
	"github.com/grafana/tempo/pkg/tempopb"
	resource "github.com/grafana/tempo/pkg/tempopb/resource/v1"
	trace "github.com/grafana/tempo/pkg/tempopb/trace/v1"
	"github.com/grafana/tempo/tempodb/backend"
	"github.com/grafana/tempo/tempodb/wal"
	"github.com/prometheus/client_golang/prometheus"
)

// Exercise the local block completion path. No service, Kafka or cluster is started.
func TestContractEdgePublicFields(t *testing.T) {
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	log := log.NewNopLogger()
	rows := []map[string]string{}
	for _, tc := range []struct{ id, declared string }{
		{"configured", "vParquet5"},
		{"explicit-default", "vParquet4"},
		{"implicit-default", ""},
	} {
		var cfg Config
		cfg.RegisterFlagsAndApplyDefaults("", flag.NewFlagSet("", flag.ContinueOnError))
		if tc.declared != "" {
			cfg.WAL.Version, cfg.BlockConfig.Version = tc.declared, tc.declared
		}
		cfg.WAL.Filepath = t.TempDir()
		cfg.ShutdownMarkerDir = cfg.WAL.Filepath
		cfg.Ring.KVStore.Mock, _ = consul.NewInMemoryClient(ring.GetCodec(), log, nil)
		cfg.PartitionRing.KVStore.Mock, _ = consul.NewInMemoryClient(ring.GetPartitionRingCodec(), log, nil)
		cfg.Ring.InstanceID, cfg.Ring.InstanceAddr = "local-0", "127.0.0.1"
		reg := prometheus.NewRegistry()
		limits, err := overrides.NewOverrides(overrides.Config{}, nil, reg)
		must(err)
		s, err := New(cfg, limits, log, reg, true)
		must(err)
		defer s.stopAllBackgroundProcesses()
		s.wal, err = wal.New(&s.cfg.WAL)
		must(err)
		instance, err := s.getOrCreateInstance(tc.id)
		must(err)
		start := uint32(time.Now().Unix())
		id := []byte("0123456789abcdef")
		tr := &tempopb.Trace{ResourceSpans: []*trace.ResourceSpans{{
			Resource: &resource.Resource{},
			ScopeSpans: []*trace.ScopeSpans{{Spans: []*trace.Span{{
				TraceId: id, SpanId: []byte("abcdefgh"), Name: "sample",
				StartTimeUnixNano: uint64(start) * 1e9, EndTimeUnixNano: uint64(start)*1e9 + 1,
			}}}},
		}}}
		must(instance.headBlock.AppendTrace(id, tr, start, start, false))
		blockID, err := instance.cutBlocks(true)
		must(err)
		ctx := context.Background()
		must(instance.completeBlock(ctx, blockID))
		block := instance.completeBlocks[blockID]
		if block == nil || len(instance.completeBlocks) != 1 {
			t.Fatal("missing unique completed block")
		}
		meta, err := backend.NewReader(s.wal.LocalBackend()).BlockMeta(ctx, blockID, tc.id)
		must(err)
		rows = append(rows, map[string]string{
			"id": tc.id, "completed": block.BlockMeta().Version, "persisted": meta.Version,
		})
	}
	body, err := json.Marshal(rows)
	must(err)
	fmt.Printf("CE_PUBLIC_FIELDS %s\n", body)
}
"""


MERGE = r"""package update

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"github.com/kptdev/kpt/pkg/lib/update/updatetypes"
	"gopkg.in/yaml.v2"
)

func TestContractEdgePublicFields(t *testing.T) {
	values := []map[string]any{}
	for _, tc := range []struct {
		id    string
		keep  bool
		local string
	}{
		{"opt-in", true, "null"}, {"opt-out", false, "null"}, {"ordinary-value", true, "local"},
	} {
		root := t.TempDir()
		write := func(folder string, keep bool, local, revision string) string {
			dir := filepath.Join(root, folder)
			if err := os.Mkdir(dir, 0700); err != nil {
				t.Fatal(err)
			}
			header := "apiVersion: kpt.dev/v1\nkind: Kptfile\nmetadata:\n  name: example\n"
			if folder == "local" {
				header += fmt.Sprintf("upstream:\n  type: git\n  git:\n    repo: https://example.invalid/example.git\n    directory: /\n    ref: main\n  updateStrategy: resource-merge\n  preserveExplicitNull: %t\n", keep)
			}
			doc := fmt.Sprintf("apiVersion: example.invalid/v1\nkind: Example\nmetadata:\n  name: sample\nspec:\n  option: %s\n  revision: %s\n", local, revision)
			for name, text := range map[string]string{"Kptfile": header, "sample.yaml": doc} {
				if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0600); err != nil {
					t.Fatal(err)
				}
			}
			return dir
		}
		params := updatetypes.Options{IsRoot: true, RelPackagePath: ".",
			LocalPath:   write("local", tc.keep, tc.local, "old"),
			OriginPath:  write("origin", false, "original", "old"),
			UpdatedPath: write("upstream", false, "original", "new")}
		if err := (ResourceMergeUpdater{}).Update(params); err != nil {
			t.Fatal(err)
		}
		data, err := os.ReadFile(filepath.Join(params.LocalPath, "sample.yaml"))
		if err != nil {
			t.Fatal(err)
		}
		var result struct {
			Spec map[string]any `yaml:"spec"`
		}
		if err := yaml.Unmarshal(data, &result); err != nil || result.Spec == nil {
			t.Fatalf("no merged resource: %v", err)
		}
		field, exists := result.Spec["option"]
		state := "absent"
		if exists {
			if field == nil {
				state = "null"
			} else if field == "local" {
				state = "local"
			} else {
				state = "other"
			}
		}
		values = append(values, map[string]any{"id": tc.id, "option": state, "revision": result.Spec["revision"]})
	}
	data, err := json.Marshal(values)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("CE_PUBLIC_FIELDS %s\n", data)
}
"""


# Omission is represented by an unset declaration or an absent external configuration.
# Both the overlay and the mismatch note use this same bounded matrix of public inputs.
LOCK_INPUTS = {
    'requested-absent': (True, False),
    'unrequested-absent': (False, False),
    'requested-enabled': (True, True),
}


def _flag_arguments():
    rows = [{'ID': mode, 'Requested': request, 'External': response}
            for mode, (request, response) in LOCK_INPUTS.items()]
    return json.dumps(json.dumps(rows, separators=(',', ':')))


OBSERVED_LOCK = r"""package bucket

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"testing"

	ceBucket "github.com/aws-controllers-k8s/s3-controller/apis/v1alpha1"
	ceAWS "github.com/aws/aws-sdk-go-v2/aws"
	ceS3 "github.com/aws/aws-sdk-go-v2/service/s3"
)

type ceBucketResponse struct {
	enabled bool
	reads   int
}

func (client *ceBucketResponse) Do(r *http.Request) (*http.Response, error) {
	if r.Method != http.MethodGet {
		return nil, fmt.Errorf("expected local read")
	}
	status := http.StatusOK
	body := "<Result/>"
	switch {
	case r.URL.Query().Has("object-lock"):
		client.reads++
		if client.enabled {
			body = "<ObjectLockConfiguration><ObjectLockEnabled>Enabled</ObjectLockEnabled></ObjectLockConfiguration>"
		} else {
			status = http.StatusNotFound
			body = "<Error><Code>ObjectLockConfigurationNotFoundError</Code><Message>no configuration</Message></Error>"
		}
	case r.URL.Query().Has("acl"):
		body = "<AccessControlPolicy><Owner><ID>sample</ID></Owner><AccessControlList/></AccessControlPolicy>"
	case r.URL.Query().Has("requestPayment"):
		body = "<RequestPaymentConfiguration><Payer>BucketOwner</Payer></RequestPaymentConfiguration>"
	}
	return &http.Response{
		Request: r, StatusCode: status, Status: fmt.Sprintf("%d %s", status, http.StatusText(status)),
		Header: http.Header{"Content-Type": {"application/xml"}},
		Body:   io.NopCloser(strings.NewReader(body)), ContentLength: int64(len(body)),
	}, nil
}

func TestContractEdgePublicFields(t *testing.T) {
	rows := []map[string]any{}
	var inputs []struct {
		ID        string
		Requested bool
		External  bool
	}
	if err := json.Unmarshal([]byte(__PINNED_FLAGS__), &inputs); err != nil {
		t.Fatal(err)
	}
	for _, tc := range inputs {
		responder := &ceBucketResponse{enabled: tc.External}
		api := ceS3.New(ceS3.Options{Region: "us-east-1", Credentials: ceAWS.AnonymousCredentials{}, HTTPClient: responder})
		rm := &resourceManager{sdkapi: api}
		desired := &ceBucket.Bucket{}
		desired.Spec.Name = ceAWS.String("example-bucket")
		if tc.Requested {
			desired.Spec.ObjectLockEnabledForBucket = ceAWS.Bool(true)
		}
		observed := desired.DeepCopy()
		if err := rm.addPutFieldsToSpec(context.Background(), &resource{ko: desired.DeepCopy()}, observed); err != nil {
			t.Fatal(err)
		}
		if responder.reads < 1 {
			t.Fatal("no Object Lock read was observed")
		}
		diff := newResourceDelta(&resource{ko: desired.DeepCopy()}, &resource{ko: observed.DeepCopy()})
		flag := observed.Spec.ObjectLockEnabledForBucket
		rows = append(rows, map[string]any{
			"id": tc.ID, "enabled": flag != nil && *flag,
			"difference": diff.DifferentAt("Spec.ObjectLockEnabledForBucket"),
		})
	}
	data, err := json.Marshal(rows)
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("CE_PUBLIC_FIELDS %s\n", data)
}
""".replace('__PINNED_FLAGS__', _flag_arguments())
