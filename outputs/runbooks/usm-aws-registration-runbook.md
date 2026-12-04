# USM AWS Registration Runbook: CP 8.1.6 Test Cluster to Confluent Cloud

Operator runbook for the cloud half of a Unified Stream Manager (USM) test: Confluent Cloud registration, AWS PrivateLink, service account, Agent deploy, validation, teardown. Written 2026-10-19 from docs only. Nothing here was executed. All IDs and secrets are placeholders.

Marker legend: **INFERRED** = command or step not shown in the docs, derived by me. **(not verified)** = could not be confirmed from the fetched docs.

Rehearse broker, controller, Connect and Agent config offline first in the local Docker sandbox at `outputs/tools/usm-sandbox/` (built separately). The sandbox cannot reach PrivateLink, so it proves config shape only, not registration.

---

## 0. Cost and risk (read first)

- **Advanced Stream Governance is required** and has its own cost. Essentials must be upgraded to Advanced. USM pricing itself was not covered by the fetched docs (not verified). Check billing before you start.
- **Telemetry and metadata leave your perimeter.** The Agent sends topic metadata (names, partitions, retention, cleanup policy and more), connector configs as key-value pairs, and cluster metrics to Confluent Cloud. Message data does not go. Connect secrets must live only in `PASSWORD`-typed properties, which are masked before being sent.
- **Use a throwaway Confluent Cloud environment and a throwaway CP cluster** with synthetic topic and connector names. Do not register anything holding client data or client naming.
- Per repo safety rule: do not point this test at any client infrastructure. The test CP cluster is yours (EC2 plus Docker Compose).
- Credentials in the downloaded config JSON are secrets. Do not commit it. Delete it at teardown.
- The `usm-agent-logcollector` tap file contains full request payloads including credentials. Treat as sensitive.

## 1. Prerequisites

| Item | Requirement | Source |
|---|---|---|
| Cloud role | Your user has `OrgAdmin` | register/overview |
| Governance | Advanced package on the target environment | register/overview |
| CP version | 7.9.6+ (7.9.x) or 8.1.0+; 8.0.x unsupported. This test: **8.1.6**. An unsupported version makes the Agent fail to connect **without an error** | get-started |
| Networking | Private networking only (AWS, Azure or Google Cloud; GCP added after 2026-10, checked 2026-12-02). No public networking. This runbook covers AWS only | register/overview |
| Region | The CP host, the VPC endpoint and the Cloud PrivateLink gateway must be in the **same AWS region**. Cross-region access points are not supported. A mismatch gives 403s | usm-network, troubleshoot |
| VPC | DNS resolution and DNS hostnames both enabled | usm-network |
| Agent version | 1.2.x (latest documented patch per the wiki is 1.2.1). 8.1.6 is not named explicitly on the compatibility pages; "8.1.x" is the range | get-started, wiki |
| Confluent CLI | >= 4.39 (requirement stated by task owner; (not verified) in fetched docs) | n/a |
| AWS CLI | v2, credentials for the VPC account with rights to create VPC endpoints and Route 53 zones | n/a |
| Payment method | Configured on the Cloud org (wizard skips billing if present) | register/overview |

## 2. Where to run the test CP cluster

**A laptop cannot reach PrivateLink.** The VPC interface endpoint only has ENIs inside your VPC, and the private hosted zone only resolves from that VPC. Docker Desktop on a Mac will fail DNS and connectivity to the access point.

Run the CP test cluster and the Agent on an **EC2 instance (or two) in the same VPC and region as the VPC endpoint**:

- Instance: Linux, Docker + Docker Compose. Size for the Agent minimum of 2 vCPU / 2 GB RAM plus the CP containers (8.1.6 KRaft broker + controller + optional Connect), so t3.xlarge or larger (INFERRED sizing).
- Reuse the Compose stack from `outputs/tools/usm-sandbox/` on that host, swapping the fake Cloud endpoint for the real `FRONTDOOR_URL`.
- Security group for the VPC endpoint must allow TCP 443 and 9092 from the instance's CIDR/SG. The docs also list 80 but mark it not required (redirect to 443 only).
- For an Agent on on-prem VMs rather than EC2, use `usm-dev-poc-runbook.md`, which adds the on-prem DNS forwarding, routing and firewall steps.
- The Agent host must be reachable only by the CP components that report to it (ports below).

Agent ports (defaults): 9901 admin (unauthenticated, never expose), 9999 control plane (`/validz`), 10000 data plane (brokers/controllers/Connect send here), 9910 monitoring (`/stats/prometheus`).

## 3. Step-by-step

Use env vars so commands are copy-paste. All values below are placeholders.

```bash
export AWS_REGION=us-east-1
export ENV_ID=env-xxxxx          # throwaway Confluent Cloud environment
export VPC_ID=vpc-xxxxxxxx
export SUBNET_IDS="subnet-aaaa subnet-bbbb"
confluent login
```

### 3.1 Upgrade the environment to Advanced governance

```bash
confluent environment update $ENV_ID --governance-package advanced
```
(Documented in complete-registration.)

### 3.2 Start registration (Console)

Console, environment, **Clusters**, **Start Unified Stream Manager setup**, choose **New agent**. The wizard walks networking, service account and config generation. The CLI/API alternatives below let you do the network pieces without the wizard. Registration of the cluster itself (3.8) can also be done by CLI.

### 3.3 Create the Ingress PrivateLink Gateway

```bash
confluent network gateway create my-usm-gateway \
  --cloud aws --region $AWS_REGION --type ingress-privatelink \
  --environment $ENV_ID
```
`--environment` is INFERRED (standard CLI flag; not shown in the doc example). Record the gateway ID `gw-xxxxx` and the **PrivateLink Service ID** (`com.amazonaws.vpce.<region>.vpce-svc-...`) from the gateway's Network overview in Console. Gateway states: `CREATED` then `READY`; `EXPIRED` if no valid access point arrives in time, in which case create a new gateway.

Do steps 3.4 and 3.5 promptly. Do not leave a gateway sitting in `CREATED`.

### 3.4 Create the VPC interface endpoint in AWS

```bash
export SVC_NAME=com.amazonaws.vpce.us-east-1.vpce-svc-xxxxxxxxxxxxxxxxx   # from 3.3
aws ec2 create-vpc-endpoint --vpc-id $VPC_ID \
  --service-name $SVC_NAME \
  --subnet-ids $SUBNET_IDS \
  --region $AWS_REGION \
  --private-dns-enabled false \
  --vpc-endpoint-type Interface
```
Critical: **`--private-dns-enabled false`** (the Console equivalent is unchecking "Enable DNS name"). Also attach a security group (INFERRED flag `--security-group-ids sg-xxxx`) with inbound TCP 443, 9092 and optionally 80 from your VPC CIDR. Record `VpcEndpointId` (`vpce-xxxxx`) and the endpoint's **DNS names** entry (`vpce-...vpce-svc-....<region>.vpce.amazonaws.com`).

INFERRED helper to read the DNS name:
```bash
aws ec2 describe-vpc-endpoints --vpc-endpoint-ids vpce-xxxxx --region $AWS_REGION \
  --query 'VpcEndpoints[0].DnsEntries[0].DnsName' --output text
```

### 3.5 Create the Access Point

```bash
confluent network access-point private-link ingress-endpoint create my-usm-ap \
  --cloud aws --gateway gw-xxxxx --vpc-endpoint-id vpce-xxxxx \
  --environment $ENV_ID
```
`--environment` INFERRED. When AWS accepts the connection, gateway and access point go to `READY`. If the endpoint stays "pending acceptance", re-check the service ID and that the account is allowed to create PrivateLink connections.

### 3.6 DNS: private hosted zone + wildcard CNAME

New access points use the `accesspoint` domain. Take the **FrontDoor URL** from the gateway in Console, e.g. `api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud`, and **remove `api-` and `.glb`** to get the zone name: `ap123.us-east-1.aws.accesspoint.confluent.cloud`. Legacy (PLATT) access points use `<id>.<region>.aws.private.confluent.cloud` instead; match the format in your config JSON.

```bash
export ZONE_NAME=ap123.us-east-1.aws.accesspoint.confluent.cloud   # placeholder
export VPCE_DNS=vpce-xxxx.vpce-svc-xxxx.us-east-1.vpce.amazonaws.com

# INFERRED: the docs describe the Route 53 console steps only
aws route53 create-hosted-zone --name $ZONE_NAME \
  --caller-reference usm-$(date +%s) \
  --vpc VPCRegion=$AWS_REGION,VPCId=$VPC_ID \
  --hosted-zone-config PrivateZone=true,Comment="usm test"
# note the returned zone id, then:
cat > /tmp/usm-cname.json <<EOF
{"Changes":[{"Action":"CREATE","ResourceRecordSet":{
  "Name":"*.${ZONE_NAME}","Type":"CNAME","TTL":60,
  "ResourceRecords":[{"Value":"${VPCE_DNS}"}]}}]}
EOF
aws route53 change-resource-record-sets --hosted-zone-id ZXXXXXXXX --change-batch file:///tmp/usm-cname.json
```
Doc rules: record name `*`, type `CNAME`, value is the **fully qualified endpoint DNS name** (not the endpoint name). Do not hardcode broker names in DNS. **The VPC must still be able to resolve public DNS**: Confluent advertises the `*.glb.confluent.cloud` name publicly and CNAMEs it into your private zone.

Verify from the EC2 host (not your laptop):
```bash
dig +short api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud   # INFERRED check
curl -sS -o /dev/null -w '%{http_code}\n' https://api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud:443
```
Expect a CNAME chain ending at private IPs in your VPC (INFERRED). Any HTTP code, even 401/404, proves the path is open.

### 3.7 Service account, roles, API keys

Required: roles **`USMAgent`** and **`DataSteward`**, plus two API keys with scopes **Schema Registry** and **Cloud resource management**. One service account per logically separate CP environment. If you create the account inside the wizard, roles and keys are assigned automatically. For the CLI path:

```bash
confluent iam service-account create usm-test-agent \
  --description "USM test agent (throwaway)"
# note sa-xxxxxx. The doc example also passes --resource-owner u-xxxxx.

confluent iam rbac role-binding create \
  --principal User:sa-xxxxxx --role USMAgent --environment $ENV_ID
# DataSteward binding: INFERRED (doc shows only USMAgent; the page says both are required)
confluent iam rbac role-binding create \
  --principal User:sa-xxxxxx --role DataSteward --environment $ENV_ID

# API keys. Resource IDs: SR cluster lsrc-xxxxx; "cloud resource management" resource is "cloud"
confluent api-key create --resource lsrc-xxxxx --service-account sa-xxxxxx --description "usm sr"
confluent api-key create --resource cloud      --service-account sa-xxxxxx --description "usm cloud"
```
The `--service-account` flag and the `cloud` resource value are INFERRED. Secrets display once. A missing role or key makes registration fail; a missing `USMAgent` binding shows as 403s in Agent logs. The wizard's auto-created path avoids these inference points; prefer it for the first run.

### 3.8 Generate the config JSON and register the cluster

In the wizard on the **Deploy USM agent** page: **Generate configuration file** (can take up to 20 minutes), wait for "Configuration file ready", download.

Register the Kafka cluster (after the Agent is deployed, per the wizard order, or by CLI):
```bash
# Kafka cluster ID: cluster.id in meta.properties on a broker/controller
sudo cat /var/lib/kafka/data/meta.properties | grep cluster.id    # path per Ansible doc; container path differs
confluent usm kafka-cluster register <KAFKA_CLUSTER_ID> \
  --name usm-test-cluster --cloud aws --region $AWS_REGION --environment $ENV_ID
confluent usm kafka-cluster list --environment $ENV_ID     # note usmkc-... ID
```
`--environment` on `register` is INFERRED (shown on `list`/`deregister`). The metadata region is derived from your private network and cannot be changed.

## 4. Config JSON and how it maps to Agent settings

AWS, new access point format:

```json
{
  "ENVIRONMENT_ID": "env-xxxxx",
  "SERVICE_ACCOUNT_API_KEY": "<cloud-resource-mgmt key>",
  "SERVICE_ACCOUNT_API_SECRET": "<secret>",
  "SCHEMA_REGISTRY_API_KEY": "<sr key>",
  "SCHEMA_REGISTRY_API_SECRET": "<secret>",
  "FRONTDOOR_URL": "https://api-<ap-id>.<region>.aws.accesspoint.glb.confluent.cloud:443",
  "SCHEMA_REGISTRY_URL": "https://<lsrc-id>-<ap-id>.<region>.aws.accesspoint.glb.confluent.cloud"
}
```
(The exact `SCHEMA_REGISTRY_URL` host pattern is as shown in the doc template; placeholders are elided there.)

| JSON field | Agent / cp-ansible setting | Notes |
|---|---|---|
| `ENVIRONMENT_ID` | `ccloud_environment_id` (Agent property `confluent.usm-agent.ccloud.environment-id`) | Must match the env the cluster is registered in, or you get 400/500 |
| `FRONTDOOR_URL` | `ccloud_endpoint` (Agent `ccloud.host` + port 443) | Docs: use `FRONTDOOR_URL` and append the port |
| `SERVICE_ACCOUNT_API_KEY` / `_SECRET` | `ccloud_credential.username` / `.password` | Agent to Cloud is **basic auth only** |
| `SCHEMA_REGISTRY_*` | Used only for hybrid Schema Registry (`usm.schema.registry.remote.*` on CP SR) | Not needed for monitoring-only test |

Property names in the Agent column come from the wiki article's read of cp-ansible source and should be diffed against the real tag (not verified here). The Agent itself is an Envoy proxy; the docs describe deploying it via Confluent for Kubernetes or cp-ansible only. A hand-rolled Docker deployment is undocumented (not verified).

## 5. Wiring brokers, controllers, Connect to the Agent

Brokers, KRaft controllers and Connect workers send telemetry to the Agent **data-plane listener** (`http(s)://<agent-host>:10000`), not to Cloud. The Agent forwards to Cloud.

Auth on the CP-to-Agent leg: unauthenticated (default), basic, or mTLS. Basic and mTLS together are not supported. For a throwaway test unauthenticated is acceptable; use mTLS if you want to mirror FSI posture.

With cp-ansible (documented path), set the Cloud variables and run:
```bash
ansible-playbook -i hosts.yml confluent.platform.all --tags=validate_usm_agent_configs
ansible-playbook -i hosts.yml confluent.platform.all \
  --tags=usm_agent,kafka_controller,kafka_broker,kafka_connect
```
Order: Agent first, then controllers, brokers, Connect (the playbook enforces this). Docs tell you to redeploy controllers, brokers and Connect so they report to the Agent.

With Docker Compose (no documented procedure, (not verified)): the property set cp-ansible 7.9.x renders is catalogued in `wiki/patterns/usm-support-matrix-cp-7-9-vs-8-1.md` section 3b (exporter `_usm` keys on brokers/controllers, `confluent.connect.metadata.events.*` on Connect). Treat as a starting point and rehearse in `outputs/tools/usm-sandbox/`. Key shape:

```properties
# Broker and controller
confluent.telemetry.exporter._usm.enabled=true
confluent.telemetry.exporter._usm.type=http
confluent.telemetry.exporter._usm.client.base.url=http://<agent-host>:10000
# Controller also needs the events.* and confluent.catalog.collector.* keys (see wiki 3b)

# Connect worker (documented minimum for manual deployments, from register-connect)
confluent.connect.metadata.events.enabled=true
confluent.connect.metadata.events.client.base.url=http://<agent-host>:10000
# Add confluent.connect.metadata.events.ssl.* only if the Agent listener uses TLS
```
USM collects topic metadata only from **KRaft** clusters. After changing Connect config, perform a rolling restart.

Known Connect gap: Connect versions 7.9.6-7.9.8, 8.1.2-8.1.4, 8.2.0-8.2.2, 8.3.0 do not emit some USM metrics by default. 8.1.6 is not on the affected list, so the workaround should not be needed (the list is from the troubleshoot page). If Connect metrics are missing anyway, apply `confluent.telemetry.exporter._usm.metrics.include` per the troubleshoot page.

## 6. Validation

1. **Agent-to-Cloud check** on the Agent host:
   ```bash
   usm-agent-validz            # default control plane port 9999
   usm-agent-validz 9510       # if you changed the port
   ```
   Container variant: `curl -s localhost:9999/validz` against the Agent container is INFERRED from the docs saying the tool hits the `/validz` endpoint on the control-plane listener. Success means credentials and connectivity are good. 401 = bad/revoked key. 503 = cannot reach the endpoint (URL, DNS, endpoint region, firewall on 443).
2. **Register** the Kafka cluster (3.8). In Console, the cluster appears on **Environment > Clusters > Confluent Platform**.
3. **Cluster card state:** expect it to show "Metrics delayed" briefly and move to "Running" once metrics arrive (the sample interval is about 60 s). The specific labels were not on the fetched pages (not verified). If it stays delayed, go to section 8.
4. **Create a topic** on the test cluster and confirm it appears in Cloud (metadata events flow). If not, grep the Agent log for `events`, and check the controller log for `TelemetryClientException`.
5. **Data Portal and stream lineage:** topics and connectors from the registered cluster should show up in Data Portal, and lineage should draw producer, topic, connector links once clients and connectors are active. These pages were not fetched, so exact UI behavior and any extra client settings are (not verified). Client metrics (KIP-714) are opt-in and off by default.
6. **Agent health:** `curl http://<agent-host>:9910/stats/prometheus` (monitoring port). Logs: `/var/log/confluent/usm-agent/usm-agent_application.log`, `usm-agent_access.log`, and `tap/` (VM install). On Kubernetes/containers use container logs.

### 6.1 Register Connect via group.id

The Connect "cluster ID" is the worker `group.id`.
```bash
sudo cat /etc/kafka/connect-distributed.properties | grep group.id    # per Ansible doc; adjust path in containers
confluent usm connect-cluster register <CONNECT_GROUP_ID> \
  --kafka-cluster-id <KAFKA_CLUSTER_ID> --cloud aws --region $AWS_REGION
confluent usm connect-cluster list --environment $ENV_ID     # note usmcc-... ID
```
Prerequisite: the Kafka cluster is registered first. Connector metadata appears on the cluster's Connectors page within a few minutes. Before registering, make sure connector secrets are only in `PASSWORD`-typed properties.

## 7. Optional: hybrid Schema Registry

Skip for a minimal monitoring test. If you add it: set `resource.extension.class=io.confluent.schema.registry.usm.UsmSchemaRegistryExtension`, `usm.schema.registry.remote.endpoint`, `.api.key`, `.api.secret` on CP Schema Registry; global mode must be `READWRITE` with no subject or context overrides; CP SR goes to `FORWARD`. RBAC and ACLs do not sync. See usm-schema page. A hybrid setup changes the schema authority to Cloud, so rebuild the throwaway CP SR afterwards instead of reversing it.

## 8. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Agent never connects, no error anywhere | Unsupported CP version (e.g. 8.0.x) | Use 7.9.6+ or 8.1.0+ |
| Gateway shows `EXPIRED` | No valid access point created in time | Create a new gateway, then redo 3.4-3.6 |
| Endpoint "pending", gateway stuck in `CREATED` | Wrong service name, or AWS account not allowed for PrivateLink | Recreate endpoint with the gateway's Service ID; confirm account |
| `validz` HTTP 503 | Cannot reach Cloud endpoint: wrong `FRONTDOOR_URL`, DNS not resolving to private IPs, SG blocks 443, endpoint in wrong region | Check DNS from the Agent host; fix zone/CNAME/SG |
| `validz` HTTP 401 | Bad or revoked API key/secret | Fix credential, restart Agent |
| DNS resolves to public IPs, or NXDOMAIN | Private hosted zone not associated with the VPC, wrong zone name (forgot to strip `api-` and `.glb`), missing `*` CNAME, or public DNS blocked | Fix zone name; associate VPC; allow public resolution |
| Endpoint created but traffic fails / wrong IPs | "Enable DNS name" left checked (`--private-dns-enabled true`) | Recreate or modify endpoint with private DNS off |
| Agent logs 403 | Service account lacks `USMAgent` role, or CP cluster and PrivateLink endpoint in different regions | Add role; align regions |
| Agent logs 400/500 | Agent points at a different environment than the registration | Align `ENVIRONMENT_ID` |
| Topic changes don't show in Cloud | Controller not pointed at the Agent (`UnknownHostException` in controller log) | Fix Agent URL in controller config, restart |
| CP components log auth failures to Agent | Basic-auth user/password mismatch between components and Agent | Align creds, restart components |
| Registration fails at wizard/CLI | Existing service account missing roles or API keys | Add `USMAgent` + `DataSteward` and both keys |
| Config generation seems hung | Provisioning API keys/endpoints takes up to 20 min | Wait; do not regenerate repeatedly |
| Topic count fluctuates (large clusters) | Snapshot too small | Raise controller snapshot size (monitor/topics page, not fetched) |
| Connect metrics missing | Affected Connect versions (not 8.1.6) | `_usm.metrics.include` override |

Advanced: `usm-agent-logcollector` (tap traffic, default 60 s, supports `-errors-only`, `-req-type`) and `usm-agent-logparser`. Run as `cp-usm-agent` user if permission errors appear.

## 9. Deregistration and teardown (order matters)

Do cloud entities first, then stop the Agent traffic, then AWS. Doc note: after deregistration the Agent keeps emitting events and Cloud rejects them until you remove the USM config from the CP components.

1. **Deregister Connect clusters** first (children before parent):
   ```bash
   confluent usm connect-cluster list --environment $ENV_ID
   confluent usm connect-cluster deregister usmcc-xxxxx --environment $ENV_ID     # prompts y/n
   ```
2. **Deregister the Kafka cluster:**
   ```bash
   confluent usm kafka-cluster list --environment $ENV_ID
   confluent usm kafka-cluster deregister usmkc-xxxxx --environment $ENV_ID
   ```
   (Connect-before-Kafka ordering is my recommendation; the docs do not state an order. INFERRED.)
3. **Remove USM config** from brokers, controllers and Connect (the `_usm` exporter and `confluent.connect.metadata.events.*` keys), then restart them. Stop and delete the Agent container(s) if no other cluster uses the Agent. With cp-ansible, removal is via the Ansible USM doc (no explicit uninstall command is given there).
4. **Cloud service account:** delete the API keys and service account (INFERRED commands):
   ```bash
   confluent api-key delete <KEY>      # repeat for both keys
   confluent iam rbac role-binding delete --principal User:sa-xxxxxx --role USMAgent --environment $ENV_ID
   confluent iam rbac role-binding delete --principal User:sa-xxxxxx --role DataSteward --environment $ENV_ID
   confluent iam service-account delete sa-xxxxxx
   ```
5. **Cloud networking:** delete the access point, then the gateway (INFERRED; the docs fetched cover create only):
   ```bash
   confluent network access-point private-link ingress-endpoint delete ap-xxxxx --environment $ENV_ID
   confluent network gateway delete gw-xxxxx --environment $ENV_ID
   ```
6. **AWS cleanup** (INFERRED, standard AWS CLI):
   ```bash
   aws route53 change-resource-record-sets --hosted-zone-id ZXXXXXXXX \
     --change-batch '{"Changes":[{"Action":"DELETE","ResourceRecordSet":{"Name":"*.'$ZONE_NAME'","Type":"CNAME","TTL":60,"ResourceRecords":[{"Value":"'$VPCE_DNS'"}]}}]}'
   aws route53 delete-hosted-zone --id ZXXXXXXXX
   aws ec2 delete-vpc-endpoints --vpc-endpoint-ids vpce-xxxxx --region $AWS_REGION
   # then delete the endpoint security group and terminate the EC2 test host
   ```
7. **Cost stop:** if the Advanced governance upgrade was only for this test, check whether the package can be downgraded or whether deleting the throwaway environment is the cleaner path (not verified; ask Confluent). Delete the throwaway environment last.
8. **Secrets:** shred the downloaded config JSON and any local credentials files.

## 10. Doc conflict (one line)

`ansible-usm.html` says the Agent cannot run on RHEL 8 (needs RHEL 9+), while get-started and sizing say RHEL 8 works from Agent 1.2.0 (Podman for 1.0.x/1.1.x); irrelevant for this container-on-EC2 test, but matters for real RHEL 8 estates.

## 11. Not verified

- Confluent CLI >= 4.39 requirement; USM and Advanced Governance pricing.
- Console wording for cluster card states ("Metrics delayed", "Running"), Data Portal and stream lineage behavior.
- Any supported Docker/Compose deployment of the Agent; the Compose wiring is by analogy to cp-ansible, rehearse in the sandbox.
- That Agent 1.2.x is formally tested against CP 8.1.6 (docs state ranges only).
- Delete commands for gateway and access point, the `--environment` and `--service-account` flags, the `cloud` resource value, and the Route 53 CLI commands (all INFERRED).
- Pages not read: USM networking page, monitor/topics page, release notes.

## Sources

Fetched in this session via confluent-docs MCP:
- https://docs.confluent.io/cloud/current/usm/register/overview.md
- https://docs.confluent.io/cloud/current/usm/register/usm-network.md
- https://docs.confluent.io/cloud/current/usm/register/usm-service-account.md
- https://docs.confluent.io/cloud/current/usm/register/deploy-agent.md
- https://docs.confluent.io/cloud/current/usm/register/complete-registration.md
- https://docs.confluent.io/cloud/current/usm/register-connect.md
- https://docs.confluent.io/cloud/current/usm/remove-agent.md
- https://docs.confluent.io/cloud/current/usm/troubleshoot.md
- https://docs.confluent.io/usm/current/get-started.html
- https://docs.confluent.io/usm/current/manage/sizing.html
- https://docs.confluent.io/usm/current/manage/metrics-metadata.html
- https://docs.confluent.io/usm/current/configure/usm-schema.html
- https://docs.confluent.io/ansible/current/ansible-usm.html

Repo context (read, not re-verified): `wiki/patterns/usm-enablement-cp-on-rhel8.md`, `wiki/patterns/usm-support-matrix-cp-7-9-vs-8-1.md`.
