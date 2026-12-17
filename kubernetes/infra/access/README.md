# access

Identities that act on the cluster besides the administrator login, and the admission policies that point out a risky request.

| Identity | Credential | Rights | Issued by |
| --- | --- | --- | --- |
| `claude`, the coding agent | client certificate, 30 days | `cluster-admin`, through `claude-cluster-admin` | [`scripts/agent-cert.sh`](../../../scripts/agent-cert.sh) |

The certificate never enters Git. It lives in its own kubeconfig, `~/.kube/claude.config`, so the administrator login is neither shared nor edited. [ADR 0016](../../../docs/decisions/0016-a-separate-identity-for-the-coding-agent.md) records why.

## Operate

```sh
scripts/agent-cert.sh check   # who the file logs in as, and how long it lasts
scripts/agent-cert.sh renew   # new key, new 30-day certificate, tested before it replaces the file
```

`renew` signs in with the administrator login (`~/.kube/config`, read only) to approve the request. Set `ISSUER_KUBECONFIG` to use another one.

## Policies

| File | Warns when |
| --- | --- |
| [`policy-data-deletion.yaml`](./policy-data-deletion.yaml) | anyone deletes a volume, a volume claim, a database or a resource type |
| [`policy-agent-rights.yaml`](./policy-agent-rights.yaml) | anyone changes a binding that names an agent, or an agent issues a credential |

They warn and record. They do not refuse a request. [ADR 0017](../../../docs/decisions/0017-admission-policies-that-warn.md) records why.

```sh
tests/access/run.sh          # on a throwaway API server
tests/access/run.sh --live   # on this cluster, reads and dry runs only
```

The marked entries, in Grafana:

```logql
{job="kube-audit"} |= "validation_failure"
```

To turn one off, delete its ValidatingAdmissionPolicyBinding from Git.

## Take the rights away

```sh
kubectl delete clusterrolebinding claude-cluster-admin
```

Argo CD puts the binding back while it is in Git, so revert the file too. A certificate cannot be revoked on its own. Without the binding it still logs in, but it may do nothing.
