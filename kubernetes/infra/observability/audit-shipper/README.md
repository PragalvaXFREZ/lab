# audit-shipper

Copies the useful part of the Kubernetes API audit log from the control plane node to Loki.

The API server writes about 100 MB of audit log an hour and Talos keeps the last ten files, so the node holds less than half a day. Almost all of it is the cluster talking to itself. The filter in [`configmap.yaml`](./configmap.yaml) keeps about 6 MB a day:

- every request from a person or an agent
- every request that an admission policy marked
- every deletion
- every change that Argo CD makes, except to its own status
- every change to rights, admission rules and certificates

It is a DaemonSet of its own, apart from the pod log collector, because it needs a different user and because a fault in one must not stop the other. It runs without root, without capabilities and without a Kubernetes token, and mounts one directory read only.

Loki keeps these lines for 30 days. Everything else in Loki is kept for 3 days.

## Read it

In Grafana, Explore, Loki:

```logql
{job="kube-audit", caller="claude"} | json | line_format "{{.verb}} {{.objectRef_namespace}}/{{.objectRef_resource}}/{{.objectRef_name}} {{.responseStatus_code}}"
```

`caller` is `claude`, `pragalva`, `argocd`, `system`, or the name of any other login.

## Limits

- The query string of a request is removed, because an `exec` request carries its command there. The node's own file still has it for a few hours.
- If the pod is down for longer than one file lasts, about an hour, the lines in between are not copied.
- A new pod reads the current file from the start. Loki drops the lines that it already has.

## Roll back

Revert the pull request that added it. Argo CD removes the pod, and the API server and the node's own log are not touched.
