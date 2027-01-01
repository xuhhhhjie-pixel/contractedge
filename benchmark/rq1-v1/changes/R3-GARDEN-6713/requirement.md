# Deployment requirement derived from public upstream report

When a Garden Kubernetes Deploy action reads a YAML manifest through `spec.files`, it must resolve the configured action name and Kubernetes provider hostname expressions before parsing the manifest. The resulting Ingress must carry a valid resource name, hostname, and backend Service name rather than sending literal `${...}` template expressions to Kubernetes.

Public evidence: upstream report reports that Garden 0.13.46 left `${this.name}` and `${providers.kubernetes.outputs.default-hostname}` unresolved in a real Ingress file and Kubernetes rejected the rendered resources. The test observes only the production file-manifest resolver and parsed Kubernetes objects; it makes no claim about API-server admission, a live cluster, or workload convergence.

A manifest may also contain an annotation whose variable is unavailable during partial resolution. This must not prevent rendering the known resource name, host and backend Service name. The representation of that unrelated annotation is outside the task. Preserve static resources.
