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


SELECTORS = r"""package controller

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
	for _, tc := range []struct{ id, ignore string }{{"ignore-zone", "zone"}, {"ignore-track", "track"}, {"no-ignore", ""}} {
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
		c.reconciliationResult.Target = []*unstructured.Unstructured{fixture("west", "new", "40%")}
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
