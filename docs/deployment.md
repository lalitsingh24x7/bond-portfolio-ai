# Deploying from a local machine

How to deploy this app to Databricks Apps from a workstation, bypassing the
GitHub Actions pipeline in `.github/workflows/ci-cd.yml`. Use this to test a
change before committing it.

The CI pipeline does the same steps with repository secrets; this runbook does
them with values from your local `.env.local`.

## Placeholders

No credentials appear in this document. Substitute these as you go:

| Placeholder | Where to get it |
|---|---|
| `<WORKSPACE_HOST>` | `DATABRICKS_HOST` in `.env.local`, e.g. `https://dbc-xxxx.cloud.databricks.com/` |
| `<DATABRICKS_PAT>` | `DATABRICKS_TOKEN` in `.env.local`. Never commit or paste into a file. |
| `<WORKSPACE_USER>` | `databricks current-user me --output json \| jq -r .userName` |
| `<WAREHOUSE_ID>` | Trailing segment of `DATABRICKS_HTTP_PATH` in `.env.local` |
| `<GENIE_SPACE_ID>` | `GENIE_SPACE_ID` in `.env.local`, or the last path segment of the Genie space URL |
| `<APP_NAME>` | `bondportfolio-dev` for the dev target, `bondportfolio` for prod |
| `<APP_SP_CLIENT_ID>` | After the first deploy: `databricks apps get <APP_NAME> --output json \| jq -r .service_principal_client_id` |

## Prerequisites

- Databricks CLI v1.0+ (`databricks --version`)
- Tables created and seeded: `sql/create_tables.sql`, then `sql/seed_demo_data.sql`
- A running SQL warehouse. Serverless warehouses idle-stop; start it with
  `databricks warehouses start <WAREHOUSE_ID>`.
- A Genie space with the four tables attached

## 1. Authenticate

The CLI prefers a cached profile in `~/.databrickscfg` over environment
variables, which silently targets the wrong workspace. Point it at an empty
config file to force PAT auth from the environment:

```bash
export DATABRICKS_HOST=<WORKSPACE_HOST>
export DATABRICKS_TOKEN=<DATABRICKS_PAT>
export DATABRICKS_CONFIG_FILE=/tmp/empty.cfg   # empty file
export DATABRICKS_AUTH_TYPE=pat

: > /tmp/empty.cfg
databricks current-user me
```

Confirm the returned identity belongs to the workspace you intend to deploy to.

## 2. Substitute the app.yaml placeholders

`src/app.yaml` ships with `DATABRICKS_HTTP_PATH_PLACEHOLDER` and
`GENIE_SPACE_ID_PLACEHOLDER` so no environment-specific values are committed.
CI rewrites them with `sed` in its ephemeral checkout. Locally you are editing
a real file, so back it up first and restore it afterwards:

```bash
cp src/app.yaml /tmp/app.yaml.orig

sed -i "s|DATABRICKS_HTTP_PATH_PLACEHOLDER|/sql/1.0/warehouses/<WAREHOUSE_ID>|" src/app.yaml
sed -i "s|GENIE_SPACE_ID_PLACEHOLDER|<GENIE_SPACE_ID>|" src/app.yaml

grep PLACEHOLDER src/app.yaml   # must return nothing
```

Restore it in step 5. Committing the substituted file would put the warehouse
and Genie IDs into version control, which is exactly what the placeholders
exist to prevent.

## 3. Deploy

Two stages. `bundle deploy` uploads the source into the workspace and creates
the app resource; `apps deploy` points the running app at that source.

```bash
databricks bundle validate --target dev
databricks bundle deploy  --target dev
```

The app is created stopped on a first deploy. Start it, then wait for the
deployment it triggers to settle — `apps start` runs its own deployment, and an
overlapping `apps deploy` fails with "active/pending deployment in progress":

```bash
databricks apps start <APP_NAME> --timeout 15m

# Poll until neither active nor pending deployment is IN_PROGRESS
databricks apps get <APP_NAME> --output json \
  | jq '{active: .active_deployment.status.state, pending: .pending_deployment.status.state}'
```

Then deploy the source:

```bash
databricks apps deploy <APP_NAME> \
  --source-code-path /Workspace/Users/<WORKSPACE_USER>/.bundle/bondportfolio/dev/files/src
```

Run the `apps` subcommands from outside the repository. Inside it the CLI
detects `databricks.yml`, enters bundle mode, and fails with
`Error: please specify target`.

## 4. Grant the app access

A deployed app runs as its own service principal, which starts with no access
to anything. All three of these are required, and omitting any one leaves the
app running but unable to return data.

**Secret scope.** `src/utils/sql_runner.py` and `src/agents/genie_agent.py`
both resolve their token as `read_secret("app-secrets", "dbx-pat") or
settings.databricks_token`. In a deployed app `DATABRICKS_TOKEN` is unset, so
the secret scope is the only source. Without it the token is an empty string
and every query fails:

```bash
databricks secrets create-scope app-secrets
databricks secrets put-secret app-secrets dbx-pat --string-value <DATABRICKS_PAT>
databricks secrets put-acl app-secrets <APP_SP_CLIENT_ID> READ
```

**Unity Catalog grants.** Run `sql/grants.sql`, replacing
`<APP_SP_CLIENT_ID>`.

**SQL warehouse.** Grant the service principal `CAN_USE` on the warehouse:

```bash
databricks warehouses update-permissions <WAREHOUSE_ID> --json '{
  "access_control_list": [
    {"service_principal_name": "<APP_SP_CLIENT_ID>", "permission_level": "CAN_USE"}
  ]
}'
```

A warehouse that grants `CAN_USE` to the `users` group does **not** cover the
app. A newly created app service principal belongs to no groups, so it needs
the grant directly. Verify with:

```bash
databricks service-principals list --output json \
  | jq '.[] | select(.applicationId == "<APP_SP_CLIENT_ID>") | .groups'
```

This failure mode presents as a hang rather than an error: the SQL connector
retries for up to 900 seconds, so the Streamlit spinner never clears and no
message reaches the UI.

**Genie space.** Grant the service principal `CAN RUN` on the space, either in
the space's share dialog or:

```bash
databricks permissions update genie <GENIE_SPACE_ID> --json '{
  "access_control_list": [
    {"service_principal_name": "<APP_SP_CLIENT_ID>", "permission_level": "CAN_RUN"}
  ]
}'
```

Use `permissions update` (PATCH, additive), not `permissions set` (PUT), which
replaces the whole ACL.

## 5. Restore and verify

```bash
cp /tmp/app.yaml.orig src/app.yaml
git status --short          # should show no modification to src/app.yaml
```

Then check the app and open it:

```bash
databricks apps get <APP_NAME> --output json \
  | jq '{url, compute: .compute_status.state, status: .app_status.state,
         deployment: .active_deployment.status.state}'
```

Expect `compute: ACTIVE`, `status: RUNNING`, `deployment: SUCCEEDED`. Open the
returned URL and confirm the Portfolio tab shows a market value rather than
"Failed to load portfolio data".

## Note for Git Bash on Windows

Git Bash rewrites values that look like POSIX paths into Windows paths when
passing them to native programs. An exported `DATABRICKS_HTTP_PATH` of
`/sql/1.0/warehouses/...` arrives as `C:/Program Files/Git/sql/1.0/...`, and
the SQL connector then fails with a bare `RequestError: Error during request to
server` and a 404 in its debug log.

Prefix the affected command with `MSYS_NO_PATHCONV=1`, which also applies to
the `--source-code-path` argument in step 3:

```bash
MSYS_NO_PATHCONV=1 databricks apps deploy <APP_NAME> \
  --source-code-path /Workspace/Users/<WORKSPACE_USER>/.bundle/bondportfolio/dev/files/src
```

The app itself is unaffected — it reads these values through pydantic with no
shell involved.

## Using OAuth instead of a stored PAT

The secret scope above exists only because the two call sites ask for a PAT.
Databricks Apps inject OAuth credentials for the service principal
automatically, which is why `src/agents/orchestrator.py` authenticates with no
token at all: it passes `None` and lets the SDK resolve credentials.

Changing `sql_runner.py` and `genie_agent.py` to do the same would remove the
secret scope, the stored PAT and its rotation from this runbook entirely. The
service principal would still need the Unity Catalog grants and the Genie
permission.
