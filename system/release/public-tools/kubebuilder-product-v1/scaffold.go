package main

import (
	"fmt"
	"os"

	"github.com/spf13/afero"

	"sigs.k8s.io/kubebuilder/v4/pkg/config/v3"
	"sigs.k8s.io/kubebuilder/v4/pkg/machinery"
	"sigs.k8s.io/kubebuilder/v4/pkg/plugins/optional/helm/v2alpha/scaffolds"
)

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "expected fixed installer path and isolated chart output")
		os.Exit(2)
	}
	cfg := v3.New()
	if err := cfg.SetProjectName("project-v4-with-plugins"); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	driver := scaffolds.NewChartScaffolder(cfg, false, os.Args[1], os.Args[2])
	driver.InjectFS(machinery.Filesystem{FS: afero.NewOsFs()})
	if err := driver.Scaffold(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
