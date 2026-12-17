# 0016 - A separate identity for the coding agent

- Status: accepted
- Date: 2026-12-18

## Context

A coding agent, Claude, does much of the work on devata from a workstation. It signed in with the administrator's client certificate, so the API audit log showed one name, `pragalva`, for both. Nothing in a log entry said whether a person or the agent had sent the request.

The options for a name of its own were:

| Option | Result |
| --- | --- |
| A client certificate with the name `claude` | One file, the same login method as today, and an end date that the API server enforces. One certificate cannot be revoked. Chosen. |
| A service account token | Deleting the account ends its tokens at once. The name is long, `system:serviceaccount:<namespace>:<name>`, the token needs a refresh helper to stay short, and the account is an object that other workloads in the namespace can use. Better for an agent that runs in the cluster. |
| Impersonation (`--as`) | The log keeps both names, but the agent still holds the administrator's certificate, and nothing makes it use the flag. |

## Decision

- The agent signs in as the user `claude` with a client certificate that lasts 30 days. The certificate has no group.
- `claude` has its own ClusterRoleBinding, `claude-cluster-admin`, in [`kubernetes/infra/access/`](../../kubernetes/infra/access). It starts with the same rights as before, so that the first change is who is named, not what works. The audit log then shows which rights are used, and later changes can narrow them from that record.
- The certificate lives in a kubeconfig of its own. [`scripts/agent-cert.sh`](../../scripts/agent-cert.sh) issues and renews it, and approves the request with the administrator login.
- Commits that the agent helps write in this repository carry a `Co-authored-by: Claude <claude@pragalva.me>` trailer.

## Consequences

- An audit entry with the user `claude` is the agent. The credential ID in the entry names the exact certificate.
- The identity does not reduce what the agent can do. It is a record, and a thing to attach rules to.
- Deleting the binding removes every right at once. The certificate still logs in until it expires.
- The certificate must be renewed once a month. If it is not, the agent loses access and nothing else does.
- A change that reaches the cluster through Git is made by Argo CD and is logged under the name of Argo CD. The commit and its pull request name the author.
