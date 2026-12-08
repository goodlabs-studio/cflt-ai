# Unified Stream Manager (USM) on Confluent Platform: Quick Start and Test Plan

Date: 2026-10-19. Target: CP 8.1.6, USM Agent 1.2.1. Facts come from `confluent-docs` unless marked **(inference)** or **(not verified)**.

## What USM is, in 60 seconds

USM makes **Confluent Cloud the control plane** (monitoring, governance, catalog, lineage, global Schema Registry) for a **self-managed CP cluster that stays the data plane**. An Envoy-based **USM Agent** sits next to CP. Brokers, KRaft controllers and Connect push telemetry and metadata to the Agent (port 10000), and the Agent forwards it to Confluent Cloud over **AWS PrivateLink or Azure Private Link**. Message data never leaves CP, and Cloud cannot send commands back.

## What you need, and what a laptop can't do

| Requirement | Detail |
|---|---|
| CP version | 7.9.6+ or 8.1.0+. **8.0.x is unsupported.** An unsupported version fails silently. |
| Confluent Cloud | An org with **Advanced Stream Governance** (this costs money). The setup user needs `OrgAdmin`. |
| Networking | AWS PrivateLink or Azure Private Link. **No public path and no GCP.** |
| CLI | Confluent CLI 4.39+ (from the CFK quick start). |

**A laptop cannot complete registration**, because there is no private path to Cloud. The test therefore has two halves:

1. **Local sandbox (done, validated):** proves the CP-side wiring and Agent mechanics.
2. **Cloud half (you run it):** PrivateLink, the service account, registration and the metrics check.

## Half 1: local sandbox (about 5 minutes)

Location: `outputs/tools/usm-sandbox/`. Topology: 1 KRaft controller, 2 brokers, Connect with a datagen source, and the Agent. It uses `cp-server:8.1.6`, `cp-server-connect:8.1.6` and `cp-usm-agent:1.2.1`. Everything binds to `127.0.0.1`.

```bash
cd outputs/tools/usm-sandbox
cp .env.example .env     # placeholders only; the render script refuses any FRONTDOOR_URL that doesn't end in .invalid
make up
make validate            # automated checks 1-6
make down                # docker compose down -v
```

Validated on 2026-10-19, with the stack torn down afterwards:
- The `_usm` exporter was created on the controller, both brokers and Connect. 8.1.6 rejected none of the telemetry keys.
- The Agent's `:9910/stats/prometheus` responds. Telemetry POSTs reached `/v1/metrics` and `/v1/events`.
- **Expected failure:** the Agent returns `503 NoHealthyUpstream`, because the Cloud host is a placeholder. That is the point where the Cloud half takes over.

**Not explained:** `Unable to submit events without credentials (HttpExporter)` appears on all nodes even with `api.key` set. It also appeared on brokers before any events config, so this wiring doesn't cause it. Check whether it persists once the Agent reaches real Cloud.

### Gotchas found while building it (these corrected earlier notes)

1. **The cp image's env-var mapping can't express the exporter name `_usm`**, so the properties are appended to `kafka.properties` through a custom compose `command`.
2. **Connect key names:** use `confluent.connect.metadata.events.client.base.url` (plus `.api.key` and `.api.secret`), with no `emitter.` segment. Only `emitter.type` keeps it. The wrong form fails with "no scheme was found".
3. **That custom command skips the image's setup script**, so `CONNECT_REST_PORT=8083` must be set explicitly.
4. **Agent mechanics:**
   - `usm-agent-start` runs `usm-agent-configgen /etc/confluent/usm-agent`, renders Envoy YAML from `usm-agent.properties`, then starts Envoy.
   - The Cloud credential is an Envoy secret file holding `Basic base64(key:secret)`.
   - `USM_AGENT_CUSTOM_ARGS` **replaces all CLI args**. Use it only for Envoy flags like `-l trace`. A `-c` in it skips configgen entirely.
5. **CFK sets `metricReporter.enabled: false` on Kafka when wiring USM.** It was not tested here, so it's unknown whether it's required.

## Half 2: Cloud registration (you run it)

Full steps are in `usm-aws-registration-runbook.md`. In outline:

1. Run the test CP on **EC2 in the PrivateLink VPC**. Reuse the sandbox compose, with the real values below.
2. In Cloud Console, go to Environment, Clusters, **Start Unified Stream Manager setup**. Upgrade the environment to Advanced Governance if prompted.
3. Build the networking: PrivateLink Gateway, VPC endpoint (**Enable DNS name unchecked**), Access Point, and a Route 53 private hosted zone with a `*` CNAME.
4. Create the service account with roles `USMAgent` and `DataSteward`, and two API keys (Schema Registry scope and Cloud resource management scope).
5. Generate the config JSON. It can take up to 20 minutes. Treat it as a secret.
6. Put `FRONTDOOR_URL`, `ENVIRONMENT_ID` and the API key into the Agent config, in `.env` (`make up` renders the Agent config from it). The render script refuses any `FRONTDOOR_URL` that doesn't end in `.invalid`, so for the real run you must edit or bypass that guard in `render-agent-config.sh`. Check the Agent with `usm-agent-validz`.
7. Register the cluster. The Kafka cluster ID is `cluster.id` in `meta.properties`. The card moves from **Metrics delayed** to **Running**.
8. Register Connect with its `group.id`, then check Data Portal and Stream lineage.
9. Tear down with `confluent usm kafka-cluster deregister` and `confluent usm connect-cluster deregister`, then remove the AWS resources.

The runbook marks its unverified commands `INFERRED`: the gateway and access-point deletes, the `DataSteward` binding, some CLI flags and all the Route 53 commands. Check those before running them.

## Test plan: pass/fail

| # | Check | Where | Pass |
|---|---|---|---|
| 1 | Exporter accepted by CP 8.1.6 | Sandbox | No unknown-config lines. **Done.** |
| 2 | Agent receives telemetry | Sandbox | POSTs on `/v1/metrics` and `/v1/events`. **Done.** |
| 3 | Agent reaches Cloud | AWS | `usm-agent-validz` is clean. |
| 4 | Cluster card shows Running | Cloud | The card leaves "Metrics delayed". |
| 5 | Topic metadata and metrics appear | Cloud | Datagen `orders` is visible in Data Portal. |
| 6 | Connect connector card appears | Cloud | Connector card present after Connect registration. |
| 7 | Stream lineage populated | Cloud | Datagen to `orders` edge. |
| 8 | Clean deregistration | Cloud and AWS | The cluster list is empty and no AWS leftovers remain. |

## Production and FSI notes

- **The test config is not production config.** It uses no auth between CP and the Agent. Production should use **mTLS** on that leg (basic or mTLS, never both). The Agent-to-Cloud leg supports basic auth only.
- **Admin port 9901 is unauthenticated.** Never expose it or scrape it.
- **Telemetry includes cluster health, topic states, connector configs and schema metadata.** Have the client's security team review the Metrics and Metadata Reference before approval.
- **Supported deployment toolsets are CFK and cp-ansible only.** The hand-wired Compose approach used here is fine for a test and unsupported in production. For the production questions, see `reference/usm-enablement-cp-on-rhel8.md` and `reference/usm-support-matrix-cp-7-9-vs-8-1.md`.
- **Never test against a client's real infrastructure from this tooling.** Use only the sandbox or a throwaway Cloud environment.

## Not verified

- USM and Advanced Governance pricing.
- Whether `metricReporter.enabled=false` is required.
- The cause of the `HttpExporter ... without credentials` message.
- UI wording and Data Portal/lineage behavior (this comes from the runbook agent and docs, and has not been checked live).
- Behavior on CP 7.9.10, which was not tested.
