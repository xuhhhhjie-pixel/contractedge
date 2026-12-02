// Run the pinned Krusty API in the checked source module selected by M4.
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"sigs.k8s.io/kustomize/api/krusty"
	"sigs.k8s.io/kustomize/kyaml/filesys"
)

const resultPath = "/scratch/rendered.yaml"

func run() int {
	if len(os.Args) < 2 || len(os.Args) > 3 ||
		(len(os.Args) == 3 && os.Args[2] != "--local-helm") {
		fmt.Fprintln(os.Stderr, "expected a registered input directory and optional --local-helm")
		return 2
	}
	root := os.Args[1]
	if filepath.Clean(root) != root || !strings.HasPrefix(root, "/input/") {
		fmt.Fprintln(os.Stderr, "input directory outside registered mount")
		return 2
	}

	options := krusty.MakeDefaultOptions()
	if len(os.Args) == 3 {
		options.PluginConfig.HelmConfig.Enabled = true
		options.PluginConfig.HelmConfig.Command = "/helm/helm"
	}
	resources, err := krusty.MakeKustomizer(options).Run(filesys.MakeFsOnDisk(), root)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Krusty.Run: %v\n", err)
		return 1
	}
	manifest, err := resources.AsYaml()
	if err != nil {
		fmt.Fprintf(os.Stderr, "ResMap.AsYaml: %v\n", err)
		return 3
	}
	if len(manifest) > 8*1024*1024 {
		fmt.Fprintln(os.Stderr, "serialized artifact exceeds 8 MiB")
		return 3
	}
	temp := resultPath + ".partial"
	err = os.WriteFile(temp, manifest, 0600)
	if err == nil {
		err = os.Rename(temp, resultPath)
	}
	if err != nil {
		_ = os.Remove(temp)
		fmt.Fprintf(os.Stderr, "publish artifact: %v\n", err)
		return 3
	}
	return 0
}

func main() { os.Exit(run()) }
