# access

Identities that act on the cluster besides the administrator login, as reviewed objects.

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

## Take the rights away

```sh
kubectl delete clusterrolebinding claude-cluster-admin
```

Argo CD puts the binding back while it is in Git, so revert the file too. A certificate cannot be revoked on its own. Without the binding it still logs in, but it may do nothing.
