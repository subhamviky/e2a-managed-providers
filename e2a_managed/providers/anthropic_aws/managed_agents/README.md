# Claude Managed Agents definitions (control plane as code)

`ant apply` is the IaC for Managed Agents: one file per resource, a plan on pull
requests, apply on merge, IDs recorded in `claude-lock.json` (commit it).

```bash
ant apply --dry-run -v agents/o2c-policy-advisor
```

The data plane (`ClaudeManagedAgentsRuntime`) only creates sessions from the stored
agent and environment ids (`DELEGATED_RUNTIME_ID`, `DELEGATED_RUNTIME_ENVIRONMENT`).

Every change of an agent makes a new version, and a session that names only the id uses the latest
one: the change reaches the application at once, without a release or a test of it. Set
`DELEGATED_RUNTIME_VERSION` to the version that the application was tested with, and raise it with a
release. `DELEGATED_RUNTIME_VERSION_REQUIRED=true` refuses to start without it; use it in production.
The version is a field of the agent (`client.beta.agents.retrieve(id).version`), and the workflow
`deploy-aws.yml` writes the ids and versions into its summary after `ant apply`. That step was tested
against the SDK with a stand-in server, not against a real workspace.

Without platform access, CI runs only the dry-run validation of these files' YAML.
