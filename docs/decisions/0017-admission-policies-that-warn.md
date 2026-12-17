# 0017 - Admission policies that warn before they block

- Status: accepted
- Date: 2026-12-18

## Context

The coding agent has its own name ([0016](./0016-a-separate-identity-for-the-coding-agent.md)), so its requests can be told apart. Nothing yet points out the few requests that are hard to undo. RBAC cannot express them: it only adds rights, and has no rule that says no.

Two tools can check a request before it is stored:

| Option | Result |
| --- | --- |
| Kyverno | More features, background scans and reports. It adds pods to a control plane node that already uses about three quarters of its memory, and when it is down its failure setting decides what happens to every request. |
| ValidatingAdmissionPolicy | Part of the API server since Kubernetes 1.30. No pods, nothing to keep running, and the same files run on a throwaway API server in CI. Chosen. |

Rules can look at the caller or at the action. Both were tried on a throwaway API server. A rule for the caller `claude` did not see a deletion that came from Git, because Argo CD makes it under its own name. A rule for the action saw both.

## Decision

- [`policy-data-deletion.yaml`](../../kubernetes/infra/access/policy-data-deletion.yaml) covers the deletion of volumes, volume claims, databases and resource types, by anyone.
- [`policy-agent-rights.yaml`](../../kubernetes/infra/access/policy-agent-rights.yaml) covers a binding that names the agent, changed by anyone, and a credential that the agent issues.
- Both use `validationActions: [Warn, Audit]` and `failurePolicy: Ignore`. They cannot refuse a request. The caller sees a warning, and the audit log marks the entry.
- [`tests/access/run.sh`](../../tests/access/run.sh) applies the files from this repository to a throwaway API server and checks that risky requests warn, normal work stays quiet, and nothing can be refused. CI runs it.

## Consequences

- A warning is a record and a prompt to stop. It does not protect anything by itself. Backups do.
- In half a day of real traffic no one deleted a volume, a claim, a database or a resource type, so a warning should be rare enough to read.
- Deleting a scratch claim looks the same as deleting a real one, so it warns too.
- Renewing the agent's certificate with the administrator login does not warn. An agent that approves its own renewal does.
- With `failurePolicy: Ignore`, a mistake in a rule is silent. The test exists to catch that.
- Blocking is a later decision. It needs a record of what these rules would have refused.
