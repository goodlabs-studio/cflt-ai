**CONFLUENT CLOUD PROVISIONING · PIPELINE RUNBOOK**

# Terraform builds the platform, a REST reconciler owns topics, RBAC and metadata, and nothing is ever deleted by a merge

Sriram Kannan, GoodLabs Studio · Version 0.1 · December 2026 · Draft for review with the platform team

## 1. Purpose and summary

This runbook builds the pipelines that run a Confluent Platform (CP) to Confluent Cloud (CC) migration and keep CC managed afterwards. There are three pipelines. Terraform builds the infrastructure. A REST reconciler builds topics, service accounts, RBAC role bindings and catalog metadata from YAML in git. A wave job runs KCP to create the cluster link and mirror topics. The KCP usage guide (`kcp-cp-to-cc-migration-guide.md`) explains why the work is split this way. The manual runbook (`kcp-cp-to-cc-manual-runbook.md`) does the same steps by hand and is the fallback when a pipeline is down.

Design rules:

- **One owner per object.** Terraform owns environments, networks, PrivateLink, DNS, clusters and the Schema Registry setup. The reconciler owns topics, service accounts, role bindings, tags and business metadata. KCP owns the migration link and the mirror topics until promote.
- **A merge never deletes.** The reconciler creates and updates only. Deletes go through a separate job with its own approval.
- **Every change is planned before it's applied.** A pull request shows the plan. Merging applies exactly that plan's kind of change, behind an environment approval.
- **Drift is reported, not fixed silently.** A scheduled read-only job fails when CC differs from git.
- **Secrets never sit in git or in logs.** API keys come from the vault at run time.
- **Calls that need the private network run on a runner inside it.** Kafka REST needs network access to the cluster, which on a PrivateLink cluster means the private path. A hosted runner doesn't have it.

We recommend this over generating Terraform for topics and role bindings with `kcp iac`. A Terraform topic layer would be a second owner next to the REST pipeline the platform team already runs, and KCP's REST engine already fits the REST side.

| Topic | Type | Covered in |
|---|---|---|
| **What runs where** | Design | Section 2 |
| **Repository layout and desired-state format** | Design | Section 3 |
| **Runners, identities and secrets** | Setup | Section 4 |
| **The three pipelines** | Build | Sections 5 to 7 |
| **Deletes, drift and failure modes** | Operations | Sections 8 and 9 |
| **Open questions and next steps** | Actions | Sections 10 and 11 |

## 2. What runs where

| Pipeline | Trigger | Writes to | API | Runner |
|---|---|---|---|---|
| **Infrastructure (Terraform)** | PR to `infra/`, merge with approval | Environments, networks, PrivateLink, clusters, Schema Registry setup | CC control plane through the Confluent provider | Any runner with egress to `api.confluent.cloud` |
| **Desired state (reconciler)** | PR to `cc-desired-state/`, merge with approval, nightly drift | Topics, topic configs, service accounts, role bindings, tags, business metadata | Kafka REST v3, IAM v2, Stream Catalog v1 | Self-hosted runner with a route to the cluster's PrivateLink endpoint |
| **Migration wave (KCP)** | Manual dispatch per wave | Cluster link (both halves) and mirror topics | Kafka REST v3 on CC, CP REST (MDS) on CP | The KCP host in the data center |

Order inside a wave:

1. Terraform has already built the cluster. Its outputs feed `cluster.yaml` (section 3.2).
2. The reconciler creates the wave's service accounts, role bindings and new topics.
3. The wave job runs KCP to create the link and mirror topics.
4. The cutover is a change window run from the manual runbook, with the reconciler's plan as evidence.
5. After promote, a PR adds the promoted topics to the YAML. The plan for that PR must show no topic changes.

## 3. Repository layout and desired-state format

### 3.1 Layout

```text
platform-config/
├── infra/                              # Terraform. Owned by the platform team.
│   └── envs/prod/                      # one root module per environment
├── cc-desired-state/                   # YAML. Read by the reconciler.
│   └── prod-cluster-1/                 # one directory per CC cluster
│       ├── cluster.yaml                # generated from Terraform outputs; never hand-edited
│       ├── platform.yaml               # tag and business metadata definitions
│       └── apps/
│           ├── payments-settlement.yaml
│           └── payments-recon.yaml
├── migration/                          # KCP manifests. One per CP cluster per wave.
│   └── cp-dc1/wave-01.yaml
├── deletes/                            # requested deletions; separate approval path
├── tools/reconcile.py                  # copied from outputs/tools/cc-rest-reconciler
└── .github/
    ├── CODEOWNERS
    └── workflows/
        ├── infra.yml
        ├── desired-state.yml
        └── migration-wave.yml
```

CODEOWNERS puts the platform team on `infra/`, `cluster.yaml`, `platform.yaml` and `deletes/`, the security team on any `role_bindings` change, and each app team on its own `apps/<app>.yaml`.

### 3.2 `cluster.yaml` comes from Terraform

The reconciler needs IDs and endpoints that only Terraform knows. The infra pipeline writes them after every apply, so nobody types an ID by hand.

```yaml
# cc-desired-state/prod-cluster-1/cluster.yaml
# Written by the infra pipeline from `terraform output -json`. Don't edit.
organization_id: 00000000-0000-0000-0000-000000000000
environment_id: env-xxxxxx
cluster_id: lkc-xxxxxx
rest_endpoint: https://<cluster-rest-host>:443          # from `confluent kafka cluster describe`; private on a PrivateLink cluster
schema_registry_id: lsrc-xxxxxx
# Schema Registry endpoint, or the Stream Catalog URL when Schema Registry PrivateLink is on.
# Confluent documents that tags and business metadata need the Stream Catalog URL in that case.
catalog_endpoint: https://<stream-catalog-or-sr-endpoint>
```

### 3.3 One file per application

```yaml
# cc-desired-state/prod-cluster-1/apps/payments-settlement.yaml
service_accounts:
  - name: payments-settlement               # one service account per application
    description: Settlement service, all environments use their own

topics:
  - name: payments.settlement.created       # <domain>.<entity>.<event>
    partitions: 6                           # only increases are allowed, and only with an explicit flag
    configs:                                # only declared keys are managed; others are reported
      retention.ms: 604800000
      cleanup.policy: delete
      min.insync.replicas: 2
    tags: [PII]
    business_metadata:
      ownership: {owner: payments-platform, cost_center: "4410"}

  - name: payments.transaction.completed    # mirrored from CP; added here only after promote
    partitions: 6
    configs:
      retention.ms: 604800000

role_bindings:
  # principal: sa:<display name>, or an id (sa-, u-, pool-) for identities this file doesn't create
  # scope: topic=<name or prefix*>, group=<name or prefix*>, transactional-id=<id>,
  #        subject=<name or prefix*>, cluster, environment
  - {principal: "sa:payments-settlement", role: DeveloperWrite, scope: "topic=payments.settlement.created"}
  - {principal: "sa:payments-settlement", role: DeveloperRead,  scope: "topic=payments.transaction.completed"}
  - {principal: "sa:payments-settlement", role: DeveloperRead,  scope: "group=payments-settlement"}
  - {principal: "pool-xxxxxx",            role: DeveloperRead,  scope: "subject=payments.*"}
```

```yaml
# cc-desired-state/prod-cluster-1/platform.yaml
tag_definitions:
  - name: PII
    description: Contains personal data
business_metadata_definitions:
  - name: ownership
    attributes: [owner, cost_center]
```

A mirror topic stays out of the YAML until it's promoted. If it's listed earlier, the reconciler skips it with a warning, because a mirror topic is read-only and its configs come from the source.

## 4. Runners, identities and secrets

### 4.1 Runners

| Runner | Placement | Needs |
|---|---|---|
| **infra** | Hosted or self-hosted | HTTPS to `api.confluent.cloud`, the Terraform state backend and the vault. |
| **cc-private** | Self-hosted in the network that has the CC PrivateLink endpoints | HTTPS to the cluster REST endpoint and the catalog endpoint on the private path, plus `api.confluent.cloud` and the vault. |
| **kcp** | The KCP host in the data center (manual runbook, section 3) | CP brokers, CP MDS, CP Schema Registry and the CC private endpoints. |

Label them (`cc-private`, `kcp`) so a job can't land on the wrong runner. Ephemeral runners are preferred; if a runner is long-lived, wipe the workspace after every job, because it holds keys while it runs.

### 4.2 Identities

Each job runs as its own CC service account with the narrowest role that does the job.

| Service account | Role and scope | Used by |
|---|---|---|
| `ci-terraform` | OrganizationAdmin, or EnvironmentAdmin if Terraform doesn't create environments | Infra pipeline |
| `ci-iam-admin` | AccountAdmin (manages service accounts in the organization) | Platform job (section 6.3), rare |
| `ci-rbac` | EnvironmentAdmin on the target environment | Reconciler role binding calls |
| `ci-topics` | CloudClusterAdmin on the target cluster, with a cluster API key it owns | Reconciler topic calls |
| `ci-catalog` | DataSteward on the environment, with a Schema Registry API key | Reconciler catalog calls |
| `ci-kcp` | CloudClusterAdmin on the target cluster, with a cluster API key | Wave job |

These are the narrowest predefined roles for each job, not narrow roles. Confluent's role reference gives CloudClusterAdmin and EnvironmentAdmin more than the job needs: both can grant access in their scope, CloudClusterAdmin manages the cluster's ACLs, and both list service account create and describe. So the split between keys limits the damage of a leaked key's scope (one cluster, one environment), not what kind of change it can make. Review and approvals in the pipeline are what stop a key being used for the wrong kind of change.

> **Recommendation for the platform team:** grant each CI service account only the role in this table and record what each key can actually do before wave 1. To test: in the sandbox, try each key against each kind of change, including creating a service account and creating a role binding at organization scope. Pass condition: each key succeeds on its own kind of change, `ci-rbac` and `ci-topics` fail on anything outside their environment or cluster, and the result table (including which keys can create service accounts) is attached to this runbook.

### 4.3 Secrets

Store each key in the vault under a path per environment and service account. The pipeline gets a short-lived vault token through the CI provider's OIDC federation, so no long-lived vault credential sits in the CI system. Map vault fields to the environment variables the reconciler reads:

| Variable | Holds |
|---|---|
| `CC_CLOUD_API_KEY`, `CC_CLOUD_API_SECRET` | Cloud API key of `ci-rbac` (or `ci-iam-admin` in the platform job) |
| `CC_KAFKA_API_KEY`, `CC_KAFKA_API_SECRET` | Cluster API key of `ci-topics` |
| `CC_CATALOG_API_KEY`, `CC_CATALOG_API_SECRET` | Schema Registry API key of `ci-catalog` |

Rotate every key on a schedule, and right away when anyone with vault access leaves. The reconciler never prints request bodies or headers.

## 5. Infrastructure pipeline (Terraform)

This pipeline already exists. It needs one addition: write `cluster.yaml` after every apply.

```yaml
# .github/workflows/infra.yml (the job that matters here)
  publish-cluster-ids:
    needs: apply
    runs-on: [self-hosted, infra]
    steps:
      - uses: actions/checkout@v4
      - name: Write cluster.yaml from Terraform outputs
        working-directory: infra/envs/prod
        run: |
          terraform init -input=false
          # Output names are this repo's choice; match them to the root module.
          terraform output -json | python3 -c '
          import json, sys, yaml
          o = {k: v["value"] for k, v in json.load(sys.stdin).items()}
          out = {k: o[k] for k in ["organization_id", "environment_id", "cluster_id",
                                   "rest_endpoint", "schema_registry_id", "catalog_endpoint"]}
          yaml.safe_dump(out, open("../../../cc-desired-state/prod-cluster-1/cluster.yaml", "w"), sort_keys=False)'
      - name: Open a PR if the IDs changed
        run: |
          git diff --quiet cc-desired-state || echo "cluster.yaml changed; open a PR for review"
```

Add the six outputs to the Terraform root module if they don't exist. A change to `cluster.yaml` goes through a PR like any other change, because a new `cluster_id` means the reconciler would point at a different cluster.

## 6. Desired-state pipeline (reconciler)

### 6.1 The reconciler

`outputs/tools/cc-rest-reconciler/reconcile.py` is the reference implementation. It reads one cluster's directory and has three modes:

| Mode | What it does | Exit code |
|---|---|---|
| `plan` | Reads CC, compares with the YAML, prints every create and update. Writes nothing. | 0, or 1 if the plan has errors (such as a partition decrease) or a read fails |
| `apply` | Rebuilds the plan and refuses to start if it has errors, then makes the creates and updates. Never deletes. | 0, or 1 on any failure. A failure part way leaves earlier changes applied and lists them; a re-run continues |
| `drift` | Same as `plan`, for a schedule. | 2 if there are pending changes, 1 on errors, 0 otherwise. Warnings don't change the exit code |

What it compares, per object:

| Object | Compared | Changes it makes | Never does |
|---|---|---|---|
| **Topic** | Exists, partition count, each declared config | Create; set declared configs with `configs:alter`; add partitions only with `--allow-partition-increase` | Delete, decrease partitions, touch an active mirror, change undeclared configs |
| **Service account** | Exists by display name | Create, only with `--with-service-accounts` | Delete or rename |
| **Role binding** | Principal, role and `crn_pattern` all match | Create | Delete |
| **Tag definition / business metadata definition** | Exists by name | Create | Change or delete a definition |
| **Topic tags** | Tag present on the topic | Add | Remove |
| **Business metadata** | Declared attributes match | Add or update | Remove |

It also warns about topics on the cluster that aren't in the YAML (orphans, skipping internal topics), configs set outside the YAML, and topics not yet visible in the catalog. Warnings don't fail `drift`, so the nightly job surfaces them in its log, not as a failure. Catalog bulk calls can return HTTP 200 with a per-item `error`; the reconciler treats any such item as a failure. Prefix role bindings (`topic=payments.*`) rely on a trailing `*` meaning a prefix in the IAM v2 `crn_pattern`. Confluent documents prefixes only through the CLI `--prefix` flag, so create one prefix binding with the CLI, read its `crn_pattern` back, and match that format before using prefixes in YAML.

It was tested against a local mock of the APIs. The request paths and bodies were checked against Confluent's published OpenAPI spec on 2 December 2026. It hasn't run against a real CC cluster yet.

> **Recommendation for the platform team:** run the reconciler against a sandbox CC cluster before it touches any shared environment. To test: three topics, two role bindings, one tag and one business metadata entry in YAML; run `apply` twice, then change one topic config in the Console and run `drift`. Pass condition: the first `apply` makes every change except tags and metadata on topics it just created (they aren't in the catalog yet), the second applies those, the third makes none, and `drift` exits 2 naming only the changed config. If the platform team's existing pipeline already does this, keep it, and use this tool only to compare behavior.

### 6.2 Workflow

```yaml
# .github/workflows/desired-state.yml
name: cc-desired-state
on:
  pull_request:
    paths: ["cc-desired-state/**"]
  push:
    branches: [main]
    paths: ["cc-desired-state/**"]
  schedule:
    - cron: "0 6 * * *"                      # nightly drift check
  workflow_dispatch: {}

permissions:
  contents: read
  id-token: write                            # OIDC token for the vault
  pull-requests: write                       # post the plan on the PR

concurrency:
  group: cc-desired-state-prod-cluster-1     # one run at a time per cluster; no racing applies
  cancel-in-progress: false

defaults:
  run:
    shell: bash                              # bash -eo pipefail, so `| tee` doesn't hide a failed exit code

env:
  STATE_DIR: cc-desired-state/prod-cluster-1

jobs:
  plan:
    if: github.event_name == 'pull_request'
    runs-on: [self-hosted, cc-private]
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/vault-secrets   # exports the CC_* variables for this cluster
        with: {cluster: prod-cluster-1}
      - run: pip install --quiet pyyaml==6.0.2
      - name: Plan
        run: python3 tools/reconcile.py plan --state "$STATE_DIR" | tee plan.txt
      - name: Post plan on the PR
        run: gh pr comment ${{ github.event.pull_request.number }} --body-file plan.txt
        env: {GH_TOKEN: "${{ github.token }}"}

  apply:
    if: github.event_name == 'push' || github.event_name == 'workflow_dispatch'
    runs-on: [self-hosted, cc-private]
    environment: prod                        # required reviewers approve before this job starts
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/vault-secrets
        with: {cluster: prod-cluster-1}
      - run: pip install --quiet pyyaml==6.0.2
      - name: Plan again on main
        run: python3 tools/reconcile.py plan --state "$STATE_DIR" | tee plan.txt
      - name: Apply
        run: python3 tools/reconcile.py apply --state "$STATE_DIR" | tee apply.txt
      - uses: actions/upload-artifact@v4       # evidence for the change record
        with: {name: "apply-${{ github.run_id }}", path: "*.txt"}

  drift:
    if: github.event_name == 'schedule'
    runs-on: [self-hosted, cc-private]
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/vault-secrets
        with: {cluster: prod-cluster-1}
      - run: pip install --quiet pyyaml==6.0.2
      - name: Drift check
        run: python3 tools/reconcile.py drift --state "$STATE_DIR"
        # Exit 2 (pending changes) or 1 (errors) fails the job. Route failed scheduled runs to the
        # platform team's alerting; this workflow has no notify step of its own.
```

The `vault-secrets` composite action is the platform team's own. It exchanges the job's OIDC token for a vault token and exports the six `CC_*` variables, masked.

### 6.3 Service account creation runs in its own job

Creating a service account is the change with the widest blast radius in this pipeline, so it runs as a separate manual job with the `ci-iam-admin` key, behind its own approval, only when a PR adds a service account. Other keys may also hold the permission (section 4.2); the separation comes from the job and its approval, not from the role.

```bash
# platform job, manual dispatch, separate environment approval
python3 tools/reconcile.py apply --state cc-desired-state/prod-cluster-1 \
  --with-service-accounts --skip topics catalog
```

The normal apply job fails on a missing service account and names it, so nothing is half-created.

## 7. Migration wave pipeline (KCP)

The wave job runs KCP on the KCP host for one manifest. It doesn't run the cutover. That's a change window run from the manual runbook.

```yaml
# .github/workflows/migration-wave.yml
name: migration-wave
on:
  workflow_dispatch:
    inputs:
      manifest: {description: "e.g. migration/cp-dc1/wave-01.yaml", required: true}
      step:
        description: KCP step to run
        type: choice
        options: [validate, dry-run, create]
        default: validate

permissions: {contents: read, id-token: write}

concurrency:
  group: "kcp-${{ inputs.manifest }}"
  cancel-in-progress: false

defaults:
  run:
    shell: bash                              # pipefail, so `| tee` keeps KCP's exit code

jobs:
  kcp:
    runs-on: [self-hosted, kcp]
    environment: ${{ inputs.step == 'create' && 'prod-migration' || 'prod-readonly' }}
    steps:
      - uses: actions/checkout@v4
      - name: Check the pinned KCP version
        # Assumes `kcp version` prints the tag (v0.11.1). Check the real output on the KCP host and adjust.
        run: test "$(kcp version | grep -o 'v[0-9.]*' | head -1)" = "v0.11.1"
      - uses: ./.github/actions/vault-kcp-credentials   # writes the per-slot credential files, chmod 600
        with: {manifest: "${{ inputs.manifest }}"}
      - name: Run KCP
        run: |
          case "${{ inputs.step }}" in
            validate) kcp migration resources validate -f "${{ inputs.manifest }}" ;;
            dry-run)  kcp migration resources create   -f "${{ inputs.manifest }}" --dry-run | tee dry-run.txt ;;
            create)   kcp migration resources create   -f "${{ inputs.manifest }}" | tee create.txt ;;
          esac
      - name: Remove credential files
        if: always()
        run: rm -rf /etc/kcp/creds/run-${{ github.run_id }}
      - uses: actions/upload-artifact@v4
        if: always()
        with: {name: "kcp-${{ inputs.step }}-${{ github.run_id }}", path: "*.txt"}
```

Rules for the wave job:

1. Run `validate`, then `dry-run`, then `create`, in three separate dispatches. Attach the dry-run artifact to the change record. `create` needs the `prod-migration` approval.
2. The manifest lists only mirrored topics. That's our rule, not a KCP limit: KCP can also create new topics, but here the reconciler owns them, so two writers never claim one topic.
3. KCP never changes an existing link; its manifest reference says existing resources are reported and never altered. Adding a later wave's consumer groups to the offset sync filter is a link config update (manual runbook, section 7.3), not a re-run of KCP.

## 8. Deletes and drift

Deletes are the one thing a merge can't do. To delete a topic or role binding:

1. Remove it from the app's YAML and add a file under `deletes/` that names the object, the reason and the change record.
2. The PR needs the platform team (and security for role bindings) per CODEOWNERS.
3. A manual job runs the delete with the Confluent CLI or REST after its own approval.

| Drift the nightly job reports | Usual cause | Fix |
|---|---|---|
| A topic config differs | Someone changed it in the Console | Revert in the Console, or update the YAML in a PR if the change was right |
| `set outside the YAML` warning | A config was added by hand or by an app | Declare it in the YAML or remove it |
| Orphan topic | Created by hand or by an app with create rights | Add it to the YAML or delete it through section 8 |
| Missing role binding | Deleted by hand | The next apply recreates it; find out who deleted it from the CC audit log |

## 9. Failure modes

### 9.1 Apply fails with HTTP 403

The job used the wrong key, or the service account lacks the role in section 4.2. Check which `CC_*` variable the failing call uses.

### 9.2 Apply stops part way

Re-run it. The plan is rebuilt from CC each time, so finished changes drop out and only the rest are made.

### 9.3 Topic or Kafka REST calls time out

The job ran on a runner without the PrivateLink path. Check the `cc-private` label and the runner's DNS for the cluster's private domain.

### 9.4 Every topic shows "not in the catalog yet" run after run

The reconciler treats a 404 from the catalog as "not there yet", so a wrong `catalog_endpoint` looks like this rather than a failure. The usual cause is pointing at the Schema Registry endpoint while Schema Registry PrivateLink is on; Confluent documents that tags and business metadata then need the Stream Catalog URL. For a topic created in the same run, one such warning is expected and the next run applies its tags.

### 9.5 Plan errors on a partition decrease

Kafka can't reduce partitions. Revert the YAML, or create a new topic and migrate to it.

### 9.6 Mirror topic shows in the plan as "active mirror; skipped"

The topic is in the YAML before promote. Remove it until the wave is promoted, then add it back.

## 10. Open questions

| Question | Owner | Why it matters |
|---|---|---|
| **Does the existing REST pipeline already plan, compare fields and report drift?** | Platform team | If it does, keep it and use the reconciler only to compare. If it doesn't, adopt the reconciler or add those three steps. |
| **Which CI system and vault are in use?** | Platform team | The workflows here are GitHub Actions. The structure carries over to other CI systems. |
| **Where can a self-hosted runner reach the CC PrivateLink endpoints?** | Network team | Topic and catalog calls fail without it. |
| **Is Schema Registry PrivateLink enabled?** | Platform team | Sets `catalog_endpoint`. |
| **Who approves `prod` and `prod-migration` environments?** | Platform team, change management | Merges and KCP creates wait on these approvals. |
| **Are role binding changes reviewed by security?** | Security team | Sets CODEOWNERS for `role_bindings`. |

## 11. Next steps

1. Platform team adds the six Terraform outputs and the `publish-cluster-ids` job.
2. Platform team creates the CI service accounts in section 4.2 and stores their keys in the vault.
3. Network team places a `cc-private` runner on the PrivateLink path.
4. GoodLabs runs the reconciler test in section 6.1 against a sandbox CC cluster and records the result in this runbook.
5. Platform team decides whether the existing REST pipeline or the reconciler owns production.
6. GoodLabs and the platform team run one wave job end to end in the sandbox: validate, dry run, create.
