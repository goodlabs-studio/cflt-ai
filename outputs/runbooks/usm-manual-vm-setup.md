# USM on VM-based Confluent Platform without cp-ansible (manual path)

Date: 2026-10-19. **Unsupported by Confluent unless they confirm otherwise.** The USM docs list only Confluent for Kubernetes and Ansible Playbooks as deployment toolsets, and none documents a manual install. This guide is the mechanical equivalent of what cp-ansible does. Use it for tests and for a pre-approved pilot.

Evidence tags: **[V]** verified in the local sandbox (`outputs/tools/usm-sandbox/`, CP 8.1.6, Agent 1.2.1, containers); **[D]** stated in Confluent docs; **[I]** inferred or taken from the cp-ansible 7.9.x source via a summarising read, so check it before use; **[N]** not verified.

## 0. Prerequisites

Every item below must be true before section 2 starts. Work through the groups in order: the Cloud side and the network take the longest, and nothing on the CP cluster changes until group E. The Cloud and network steps themselves are in `usm-aws-registration-runbook.md` section 3. This section is the checklist, not the procedure.

### 0.1 Confluent Cloud org and environment

| # | Requirement | Evidence |
|---|---|---|
| A1 | The person running registration holds `OrgAdmin`. | [D] |
| A2 | The target environment is on the **Advanced** Stream Governance package. Essentials is not enough, and the upgrade is billed. | [D] |
| A3 | The org has a payment method on file. Without one, the wizard stops at billing. | [D] |
| A4 | A service account exists for this CP environment, one account per logically separate CP environment (dev and prod each get their own). One Agent reports to one Cloud environment, set by `ccloud.environment-id`. Further CP clusters in that environment can reuse the Agent through the wizard's **Existing agent** option. | [D] |
| A5 | The service account holds `USMAgent` on the environment. A missing binding shows as 403s in the Agent log. | [D] |
| A6 | The service account holds `DataSteward`. Registration fails without it. The docs' CLI example shows only the `UsmAgent` binding, so add `DataSteward` the same way. | [D] |
| A7 | Two API keys exist for the service account: one scoped to Schema Registry, one to Cloud resource management. Both secrets are in your vault. | [D] |
| A8 | The config JSON is generated (wizard, **Deploy USM agent** page, up to 20 minutes) and stored in your vault, not on the Agent host. It also carries the Schema Registry key, which the Agent doesn't need. | [D] |
| A9 | Confluent CLI 4.39 or later on the operator workstation. | [N] |

### 0.2 Network path from the Agent to Cloud

| # | Requirement | Evidence |
|---|---|---|
| B1 | Private networking on AWS, Azure or Google Cloud. There is no public path. GCP support was added after the 2026-10 check. The registration runbook covers AWS only. | [D] (checked 2026-12-02) |
| B2 | The ingress PrivateLink gateway, the VPC endpoint and the access point are in the **same AWS region**. A cross-region access point gives 403s. | [D] |
| B3 | The VPC has DNS resolution and DNS hostnames enabled. | [D] |
| B4 | The VPC endpoint is created with **private DNS disabled**, and its security group allows TCP 443 and 9092 from the Agent's source range (rule R4 in 0.7). The docs also list TCP 80 but mark it as not required: it only redirects to 443. | [D] |
| B5 | A Route 53 private hosted zone named `<ap-id>.<region>.aws.accesspoint.confluent.cloud` (the FrontDoor host without `api-` and `.glb`), associated with the endpoint's VPC, holds a wildcard `*` CNAME to the endpoint's regional DNS name. Resolution is two-step: public DNS turns `api-<ap-id>...glb.confluent.cloud` into a CNAME in the private zone, so the Agent's resolver must reach **public DNS** for `confluent.cloud` as well as the private zone. | [D] (checked 2026-12-02) |
| B6 | If the Agent host is outside AWS (on-prem VMs), a routed path into that VPC exists (Direct Connect or site-to-site VPN), on-prem DNS forwards the access point zone (not all of `confluent.cloud`) to a Route 53 Resolver inbound endpoint, and on-prem DNS still resolves the public `glb.confluent.cloud` names. Without the forward, the Agent returns 503 `NoHealthyUpstream` on every request. Firewall rules R3 to R6 in 0.7. | [I] |
| B7 | The egress firewall allows the Agent host to reach the endpoint on TCP 443 (rule R3 in 0.7). | [D] |

### 0.3 Agent host

The Agent doesn't need a dedicated VM. For a test it can share a utility or Connect VM; see `usm-native-package-install.md` for the trade-offs. Production uses two dedicated hosts for HA.

| # | Requirement | Evidence |
|---|---|---|
| C1 | At least 2 vCPU and 2 GB RAM. | [D] |
| C2 | RHEL 9, or RHEL 8 with Agent 1.2.0 or later. The 1.2.1 RPM installed and ran under systemd on AlmaLinux 8.10, a RHEL 8 rebuild, in a container. Not yet run on a real RHEL VM. | [D], [V] |
| C3 | The host can reach `packages.confluent.io/confluent-usm-agent/rpm`, or the RPM is mirrored internally for an air-gapped install. | [V] |
| C4 | A non-login service user exists for the Agent. The RPM creates none. | [V] |
| C5 | Ports 9901, 9999, 10000 and 9910 are free. Check for a custom `JMX_PORT` if the host is shared. All four are configurable. | [D] |
| C6 | Port 9901 (admin, unauthenticated) listens only on `127.0.0.1`. That is the default; confirm it with `ss -ltnp` after start (0.7). | [D] |
| C7 | The credential files under `secrets/` will be set to 0600, owned by the service user, before any real value is written. The RPM ships them world-readable. | [V] |

### 0.4 CP cluster

| # | Requirement | Evidence |
|---|---|---|
| D1 | CP 7.9.6 or later, or 8.1.0 or later, on every broker, controller and Connect node. 8.0.x is unsupported, and an unsupported version fails with no error. Target the latest patch (7.9.10 or 8.1.6). | [D] |
| D2 | The cluster runs **KRaft**. USM collects topic metadata only from KRaft clusters. | [D] |
| D3 | The brokers run Confluent Server (`cp-server`), not Apache Kafka. The `_usm` exporter is part of Confluent's telemetry reporter. | [I] |
| D4 | Every broker, controller and Connect worker can reach the Agent on TCP 10000 (rule R1 in 0.7). Apart from the Prometheus scrape on 9910, nothing else needs to reach it. | [D] |
| D5 | `/tmp` on the CP nodes is not mounted `noexec`, or `java.io.tmpdir` points somewhere that allows exec. With `noexec`, broker telemetry dies silently because zstd-jni can't load. | [V] |
| D6 | The CP-to-Agent auth mode is chosen: none (test only), basic, or mTLS. Never basic and mTLS together. For mTLS, certificates for the Agent and CA trust on every CP node are issued. | [D] |
| D7 | The current `metric.reporters` value on every Connect worker is recorded. Section 3 replaces it. | [V] |

### 0.5 Change and support

| # | Requirement | Evidence |
|---|---|---|
| E1 | A change window covers a rolling restart of every controller, broker and Connect worker, with the rollback in section 6 attached. | [D] |
| E2 | Security has signed off on what leaves the network: topic metadata, connector configs and cluster metrics go to Cloud; message data does not. | [D] |
| E3 | Confluent has answered in writing whether hand-applied config on VMs is supported. On Platinum support, ask first. For a dev test, record the answer as pending and proceed. | [N] |

### 0.6 Values to record

Fill this in during the prerequisites. The same names become the pipeline's input variables later, so keep them as written.

| Variable | Where it comes from | Secret |
|---|---|---|
| `CC_ENVIRONMENT_ID` | Cloud Console or `confluent environment list` (`env-...`) | No |
| `CC_REGION` | Region of the gateway and endpoint | No |
| `USM_SERVICE_ACCOUNT_ID` | `sa-...` from A4 | No |
| `USM_CLOUD_API_KEY` / `USM_CLOUD_API_SECRET` | A7, Cloud resource management key | Yes, vault reference only |
| `USM_GATEWAY_ID` | `gw-...` from the ingress gateway | No |
| `USM_VPC_ENDPOINT_ID` | `vpce-...` from B4 | No |
| `USM_ACCESS_POINT_ID` | Access point from registration | No |
| `USM_FRONTDOOR_HOST` | FrontDoor URL without `https://` and `:443` | No |
| `USM_AGENT_HOSTS` | Agent host FQDNs, comma-separated for HA | No |
| `USM_CP_AUTH_MODE` | `none`, `basic` or `mtls` from D6 | No |
| `KAFKA_CLUSTER_ID` | `cluster.id` in `meta.properties` on any broker or controller | No |
| `CONNECT_GROUP_IDS` | `group.id` of each Connect cluster to register | No |
| `CONNECT_EXISTING_METRIC_REPORTERS` | D7 | No |

### 0.7 Firewall rules

Hand this table to the network team as the complete rule set for one Agent. Every connection starts on-prem: the Agent connects out to Cloud and CP connects to the Agent, so no inbound rule from Cloud is needed. The Command Handler page states that "Confluent Cloud never opens a connection to your network" [D], and an AWS interface endpoint only accepts connections that start in your VPC. Firewalls must still pass return traffic: stateful firewalls and security groups do this automatically, while stateless ACLs (AWS network ACLs, some on-prem ACLs) need the ephemeral-port return rule. The Agent needs IPv4 to reach Cloud; IPv6-only is unsupported [D]. Rows B4, B6, B7, C3, C6 and D4 above point here.

| # | Source | Destination | Port / protocol | Enforced at | Purpose | Evidence |
|---|---|---|---|---|---|---|
| R1 | Every broker, controller and Connect worker (host IPs, not the subnet) | Agent host | TCP 10000 | Agent host firewall, plus any network firewall between CP and the Agent | Telemetry, catalog events and Connect metadata into the Agent (dataplane listener) | [D] |
| R2 | Prometheus server only | Agent host | TCP 9910 | Agent host firewall | Scraping `/stats/prometheus`. The listener binds to all interfaces and carries the same auth as 10000, so with no auth the firewall is the only control. Skip the rule if nothing scrapes the Agent. | [D] |
| R3 | Agent host | VPC endpoint ENI IPs (one per AZ subnet) | TCP 443 | On-prem egress firewall, Direct Connect or VPN ACLs | Agent to Cloud over PrivateLink. All metadata and metrics take this path. | [D] |
| R4 | Agent source range (as seen in the VPC after NAT, if any) | VPC endpoint security group | TCP 443, TCP 9092 inbound | AWS security group | Confluent's documented endpoint rule set. TCP 80 is listed but not required: it only redirects to 443. | [D] |
| R5 | On-prem DNS servers | Route 53 Resolver inbound endpoint IPs | TCP and UDP 53 | On-prem egress firewall, the resolver endpoint's security group | Forwarding the access point zone `<ap-id>.<region>.aws.accesspoint.confluent.cloud` so the FrontDoor name resolves to the endpoint. Without it, every Agent request returns 503 `NoHealthyUpstream`. | [I] |
| R6 | Agent host (through on-prem DNS) | Public DNS | TCP and UDP 53 | Existing DNS egress | Resolving the public `api-<ap-id>...glb.confluent.cloud` name, which CNAMEs into the private zone (B5). Most estates already allow this; confirm it isn't blocked for the Agent host. | [D] |
| R7 | Agent host | `packages.confluent.io` | TCP 443 | On-prem egress firewall or proxy | RPM install and upgrades. Drop the rule if the RPM is mirrored internally (C3). Install-time only. | [V] |

**Bind locally, no rule:**

| Port | Listener | Why there is no rule |
|---|---|---|
| 9901 | Admin | Unauthenticated, binds to `127.0.0.1` by default [D]. Never open it. Check with `ss -ltnp \| grep 9901` after start. |
| 9999 | Controlplane | Nothing remote needs it. Run the section 2 health checks on the Agent host against `localhost` and keep the port closed at the host firewall [I]. |

**On a shared host.** If the Agent runs on an existing VM, such as the Control Center host, R1 and R2 are new inbound openings on that VM's own firewall (firewalld or iptables). Scope R1 to the CP node IPs and R2 to the Prometheus IP. The VM's existing rules stay as they are, and none of the Agent ports overlap Control Center's defaults [I].

Example for firewalld on RHEL, with source IPs filled in from your inventory:

```bash
# R1: only CP nodes reach the dataplane listener
sudo firewall-cmd --permanent --new-zone=usm-cp
sudo firewall-cmd --permanent --zone=usm-cp --add-source=<broker-1-ip>/32   # repeat per broker, controller, Connect worker
sudo firewall-cmd --permanent --zone=usm-cp --add-port=10000/tcp
# R2: only Prometheus scrapes the monitoring listener
sudo firewall-cmd --permanent --new-zone=usm-prom
sudo firewall-cmd --permanent --zone=usm-prom --add-source=<prometheus-ip>/32
sudo firewall-cmd --permanent --zone=usm-prom --add-port=9910/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --list-all-zones | grep -A8 -E '^usm-(cp|prom)'
```

> **Outbound proxy.** Many regulated estates force outbound HTTPS through a proxy. R3 must go direct to the endpoint ENIs, not through the proxy, because the proxy can't reach the private endpoint and the Agent has no documented proxy setting (checked 2026-12-02). Add the FrontDoor host and the endpoint IPs to the proxy bypass list, or route the Agent host's egress around the proxy. To test: from the Agent host, `curl -sv https://<frontdoor-host>/` connects to an endpoint ENI IP, not the proxy.

The rules above cover a single Agent with no auth or mTLS on the CP leg. mTLS changes no ports. An HA pair adds the second Agent host to R1 to R3 and R5, plus whatever load balancer sits in front of the pair, which is out of scope here.

## 1. Pick the Agent host

Use a host that meets 0.3 and can reach the PrivateLink endpoint (0.2). Default ports: 9999 controlplane, 10000 dataplane, 9910 monitoring (`/stats/prometheus`), 9901 admin. Never expose or scrape 9901 [D].

- **Native package (recommended on RHEL 8 and 9): [V] in a RHEL 8 rebuild.** `confluent-usm-agent` 1.2.1 from `packages.confluent.io`, run under systemd. Repo, service user, drop-in and file permissions are in `usm-native-package-install.md`. Logs go to `journalctl -u usm-agent`.
- **Container (Podman or Docker): [V] in Docker.** Image `confluentinc/cp-usm-agent:1.2.1`. Use it where installing packages on the host isn't allowed.

A doc conflict remains: `ansible-usm.html` says the Agent cannot run on RHEL 8, while the Get Started page says it can with 1.2.0 or later. The native test above agrees with Get Started. Confluent hasn't confirmed which is current.

## 2. Configure and run the Agent [V for the container route]

The image entrypoint `/usr/bin/usm-agent-start` runs `usm-agent-configgen /etc/confluent/usm-agent`. That renders Envoy YAML from `usm-agent.properties`, then starts Envoy.

`/etc/confluent/usm-agent/usm-agent.properties`:

```properties
confluent.usm-agent.listener.admin.port=9901
confluent.usm-agent.listener.monitoring.port=9910
confluent.usm-agent.listener.controlplane.port=9999
confluent.usm-agent.listener.dataplane.port=10000
confluent.usm-agent.ip.dual.stack.enabled=auto

# Inbound leg (CP -> Agent). Sandbox used no auth. For production use mTLS, never basic + mTLS together [D].
confluent.usm-agent.listener.dataplane.basic.auth.enabled=false
confluent.usm-agent.listener.dataplane.ssl.enabled=false

# Outbound leg (Agent -> Cloud). Basic auth only [D].
confluent.usm-agent.ccloud.environment-id=env-xxxxx
confluent.usm-agent.ccloud.host=api-<ap-id>.<region>.aws.accesspoint.glb.confluent.cloud   # [I] FRONTDOOR_URL without https:// and :443
confluent.usm-agent.ccloud.port=443
confluent.usm-agent.ccloud.ssl.enabled=true
confluent.usm-agent.ccloud.ssl.trusted.ca.location=/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem
confluent.usm-agent.ccloud.basic.auth.credential.location=/etc/confluent/usm-agent/secrets/ccloud_credential.yaml
```

`secrets/ccloud_credential.yaml` (an Envoy secret; `<b64>` is `base64("<API_KEY>:<API_SECRET>")`):

```yaml
resources:
  - "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret"
    name: credential
    generic_secret:
      secret:
        inline_string: "Basic <b64>"
```

Run it (Podman or Docker; the Docker form is the one tested):

```bash
podman run -d --name usm-agent --restart=always \
  -p 10000:10000 -p 9999:9999 -p 9910:9910 \
  -v /etc/confluent/usm-agent/usm-agent.properties:/etc/confluent/usm-agent/usm-agent.properties:ro \
  -v /etc/confluent/usm-agent/secrets/ccloud_credential.yaml:/etc/confluent/usm-agent/secrets/ccloud_credential.yaml:ro \
  confluentinc/cp-usm-agent:1.2.1
```

- **Do not publish 9901.**
- **`USM_AGENT_CUSTOM_ARGS` replaces all CLI args.** Use it only for Envoy flags such as `-l trace`. A `-c` in it skips configgen entirely [V].
- Wrap the container in a systemd unit for restarts on the VM **[I]**. Keep the credential file mode 0600 and readable only by the container user, with the secret in your vault.
- Routes: `/v1/events` goes to Cloud `/mr/v1/events` and `/v1/metrics` goes to `/tr/v1/metrics`. Everything else returns 404 [V].

**Check before touching CP** (run on the Agent host; 9999 stays closed to remote hosts per 0.7):

```bash
curl -s http://localhost:9999/validz        # controlplane health [V route exists]
curl -s http://localhost:9910/stats/prometheus | grep -c envoy
usm-agent-validz                           # [D] the documented check; in a container, run it via exec [N]
```

In Envoy stats, `envoy_cluster_membership_total{envoy_cluster_name="ccloud"}` must be above 0. It was 0 in the sandbox because the host was a placeholder.

## 3. Wire the CP components to the Agent

Append these to each component's properties file, then restart. Don't hand-edit via environment variables if you use the container image: its env mapping can't express the exporter name `_usm` [V]. On a VM you edit the files directly, so this doesn't apply.

Replace `<AGENT>` with the Agent host. Use `http://` for no auth and `https://` for TLS or mTLS. With no auth, set `api.key` and `api.secret` to the literal `dummy`.

**Brokers**, `server.properties` [V on 8.1.6]:

```properties
confluent.telemetry.exporter._usm.enabled=true
confluent.telemetry.exporter._usm.type=http
confluent.telemetry.exporter._usm.client.base.url=http://<AGENT>:10000
confluent.telemetry.exporter._usm.client.request.timeout.ms=60000
confluent.telemetry.exporter._usm.buffer.batch.items.max=4000
confluent.telemetry.exporter._usm.buffer.inflight.submissions.max=10
confluent.telemetry.exporter._usm.buffer.pending.batches.max=80
confluent.telemetry.exporter._usm.api.key=dummy
confluent.telemetry.exporter._usm.api.secret=dummy

confluent.client.topic.metrics.manager=org.apache.kafka.server.metrics.PlatformClientTopicMetricsManager
confluent.consumer.lag.emitter.enabled=true
confluent.consumer.lag.calculator.enabled=true
confluent.consumer.group.status.enabled=true
confluent.consumer.lag.calculator.empty.lag.retention.ms=86400000
```

**KRaft controllers** get the same `_usm` block, plus the catalog events block [V on 8.1.6]:

```properties
confluent.telemetry.exporter._usm.events.enabled=true
confluent.telemetry.exporter._usm.events.client.base.url=http://<AGENT>:10000
confluent.telemetry.exporter._usm.events.client.request.timeout.ms=60000
confluent.telemetry.exporter._usm.events.api.key=dummy
confluent.telemetry.exporter._usm.events.api.secret=dummy
confluent.telemetry.exporter._usm.events.filtering.enabled=true
confluent.telemetry.exporter._usm.events.filtering.routes.allowed=catalog-events
confluent.catalog.collector.enable=true
confluent.catalog.collector.destination.topic=catalog-events
confluent.catalog.collector.full.configs.enable=true
confluent.catalog.collector.multitenant.topics.enable=false
confluent.catalog.collector.max.bytes.per.snapshot=52428800
```

**Connect**, `connect-distributed.properties` [V on 8.1.6]:

```properties
metric.reporters=io.confluent.telemetry.reporter.TelemetryReporter
confluent.telemetry.exporter._usm.enabled=true
confluent.telemetry.exporter._usm.type=http
confluent.telemetry.exporter._usm.client.base.url=http://<AGENT>:10000
confluent.telemetry.exporter._usm.api.key=dummy
confluent.telemetry.exporter._usm.api.secret=dummy
confluent.connect.metadata.events.enabled=true
confluent.connect.metadata.events.emitter.type=cloud.events.http
confluent.connect.metadata.events.client.base.url=http://<AGENT>:10000
confluent.connect.metadata.events.api.key=dummy
confluent.connect.metadata.events.api.secret=dummy
```

Two traps found in the sandbox:
- The Connect metadata keys have **no `emitter.` segment** except for `emitter.type`. With `emitter.client.base.url`, Connect fails with "no scheme was found" [V]. The earlier wiki section 3b has this wrong.
- `metric.reporters` on Connect **replaces** any existing value. Keep your existing reporters in the list.

**Auth on the CP-to-Agent leg (production) [I]:**
- Basic: set the Agent's `...dataplane.basic.auth.enabled=true` and a credential file (`cp_credential.yaml`, htpasswd-style, default `admin/admin`, so change it [V default]). Set the `api.key` and `api.secret` keys to the real user and password.
- TLS or mTLS: set `...https.ssl.protocol=TLSv1.2` and the truststore keys. For mTLS add the keystore keys (`..._usm.https.ssl.keystore.location`, `.keystore.password`, `.key.password`), and mirror them on the `events.*` and `confluent.connect.metadata.events.*` keys. The Agent side needs `...dataplane.ssl.enabled=true`, `...ssl.client.auth.enabled=true` and the server cert, key and client-CA locations. These names are from cp-ansible and have **not** been tested. Prove them in a sandbox first.

## 4. Roll it out

1. Start the Agent and confirm the Cloud connection (section 2).
2. Restart **controllers first, one at a time**, waiting for quorum to recover. Then **brokers one at a time**, waiting for no under-replicated partitions. Then Connect workers. This is the normal rolling-restart discipline; the docs give no USM-specific order for a manual install **[N]**. cp-ansible's documented run is `--tags=usm_agent,kafka_controller,kafka_broker,kafka_connect`, which suggests the Agent starts first [D].
3. Check each component's log:

```bash
grep -E "Creating http exporter named '_usm'" <component>.log        # [V] expected
grep -E "isn't a known config" <component>.log | grep -i usm          # [V] must be empty
grep -E "No EventEmitter configured" controller.log                   # [V] must be empty
```

4. On the Agent, confirm traffic. `envoy_http_downstream_rq_total{...prefix="dataplane"}` must be above 0, and `journalctl -u usm-agent | grep 'POST /v1'` (native) or `docker logs usm-agent | grep 'POST /v1'` (container) must show requests with status 200, not 503.

## 5. Register in Cloud

1. In the Cloud wizard, enter the Kafka cluster ID from `cluster.id` in `meta.properties` [D].
2. The card shows **Metrics delayed**, then **Running** once metrics flow [D].
3. Register Connect from the Connector page with the worker's `group.id` [D].

## 6. Rollback

- Remove the `_usm` and `confluent.catalog.collector.*` lines, plus the Connect metadata keys, then roll-restart. Restore the original `metric.reporters` on Connect.
- Stop the Agent.
- Deregister: `confluent usm kafka-cluster deregister <usmkc-id> --environment <env-id>` and `confluent usm connect-cluster deregister <usmcc-id> --environment <env-id>` [D].

## 7. What can go wrong

| Symptom | Likely cause |
|---|---|
| Agent returns 503 `NoHealthyUpstream` on every POST | The Agent can't resolve or reach `ccloud.host`. Check the Route 53 zone, endpoint security group, and `ccloud` cluster membership. |
| Nothing in Cloud, no errors anywhere | Unsupported CP version (silent) [D]. |
| Connect fails at start with "no scheme was found" | The wrong `emitter.` key form (section 3). |
| `Unable to submit events without credentials (HttpExporter)` | Seen in the sandbox even with credentials set. Unexplained, benign there. Check whether it persists against real Cloud. |
| Agent ignores your settings | `USM_AGENT_CUSTOM_ARGS` contains `-c`, so configgen was skipped. |

## 8. Not verified

- A native-package Agent install on a real RHEL VM (tested only in an AlmaLinux 8.10 container), including SELinux contexts.
- Reaching the access point from on-prem over Direct Connect or VPN with DNS forwarding (B6), and the firewall rules R3 to R6 that path depends on.
- Agent behavior behind an outbound HTTPS proxy (0.7).
- All of the mTLS and basic-auth key names above.
- CP 7.9.x. The keys were only exercised on 8.1.6.
- Connect `metric.reporters` merge behavior and whether CFK's `metricReporter.enabled=false` is needed.
- Rolling-restart order for USM specifically.
- Whether Confluent will support this configuration.

## Sources

- https://docs.confluent.io/usm/current/get-started.html
- https://docs.confluent.io/cloud/current/usm/register/deploy-agent.md
- https://docs.confluent.io/usm/current/quickstart.html
- https://docs.confluent.io/usm/current/manage/networking.html
- https://docs.confluent.io/usm/current/manage/sizing.html (monitoring port, admin bind)
- https://docs.confluent.io/cloud/current/usm/register/usm-network.html (endpoint security group ports, checked 2026-12-02)
- Sandbox: `outputs/tools/usm-sandbox/` (config files, README, validate script)
- cp-ansible 7.9.x source via the earlier wiki read (`wiki/patterns/usm-support-matrix-cp-7-9-vs-8-1.md`, section 3b)
