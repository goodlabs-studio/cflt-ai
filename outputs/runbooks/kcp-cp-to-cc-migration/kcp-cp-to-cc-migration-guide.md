# KCP migration guide: Confluent Platform to Confluent Cloud, with Terraform for infrastructure and REST for topics, RBAC and metadata

Sriram Kannan, GoodLabs Studio · Version 0.3 · December 2026 · Draft for review with the platform team

## 1. Purpose and summary

This guide is how we use KCP (`confluentinc/kcp`) to move topics, consumer offsets, access and schemas from on-prem Confluent Platform (CP) to Confluent Cloud (CC). It covers the tool, the order we run it in, what KCP leaves to us, and which provisioning method owns each object on CC. It's checked against KCP v0.11.1 (released 12 November 2026, still the latest on 2 December 2026) and the Confluent Cloud docs on the same date.

KCP supports CP as a source. That's recent. Earlier releases could scan a self-managed cluster, but CP support was only stated in the docs from v0.10.0-beta.1 (24 September 2026), and the direct-API engine that builds a source-initiated link from CP stayed hidden until v0.10.0 (26 October 2026) exposed it as `kcp migration resources`. A trial before late October would have found no supported way to migrate from CP. Section 3.1 lists what changed.

The provisioning split is fixed. Terraform owns infrastructure: environments, networks, PrivateLink, DNS, clusters and the Schema Registry setup. The REST pipeline owns topics, RBAC role bindings, service accounts and catalog metadata. KCP fits that split, because `kcp migration resources` works through the REST APIs and writes no Terraform. The `kcp iac` generators write Terraform; we use their output as reviewed input to the REST pipeline's desired state and don't apply it.

In short:

- We scan each CP cluster with `kcp scan clusters --source-type apache-kafka` and build a plan with `kcp report plan`, which now accepts CP. `kcp discover` is MSK-only.
- We create the migration link and mirror topics with `kcp migration resources create`, source-initiated from CP, so the data center opens no inbound rule. KCP only creates; it never changes or deletes.
- The REST pipeline creates new (non-mirrored) topics, all RBAC role bindings, service accounts and catalog metadata. After promote it adopts the mirrored topics into its desired state, so each topic has one owner.
- KCP doesn't read CP RBAC role bindings, doesn't authenticate with Kerberos or Kafka OAuth, and doesn't touch catalog tags or business metadata. Section 4.3 covers each gap.
- A wave can mix mirrored and new topics. Mirrored topics keep history and consumer offsets. New topics start empty, and their consumers start after the CP backlog drains. Section 4.4 sets the rules.
- Promote is the only step that can't be undone. Until promote, rollback is stopping consumers on CC and starting them again on CP.

Two runbooks carry out this design. `kcp-cp-to-cc-manual-runbook.md` runs every step by hand and is the sandbox rehearsal. `cc-rest-provisioning-pipeline-runbook.md` builds the Terraform, reconciler and KCP wave pipelines.

| Topic | Type | Covered in |
|---|---|---|
| **Entry criteria for each CP cluster** | Prerequisites | Section 2 |
| **What changed in KCP for CP, and what it does** | Design | Section 3 |
| **Which method owns each CC object, and mixed waves** | Design | Section 4 |
| **Install and credentials** | Setup | Section 5 |
| **Assess, define, migrate, cut over** | Runbook | Sections 6 to 9 |
| **What goes wrong and what to do** | Failure modes | Section 10 |
| **Open questions and next steps** | Actions | Sections 11 and 12 |

## 2. Starting point and entry criteria

### 2.1 What is in place

| Component | Current state |
|---|---|
| **Target** | Confluent Cloud on AWS, clusters on PrivateLink. Allowed regions are us-east-1 and us-west-2. Built by Terraform. |
| **Topics, RBAC and metadata on CC** | Managed by a REST pipeline driven by YAML desired state in version control. |
| **Source** | On-prem CP. Versions, metadata mode (ZooKeeper or KRaft), listeners and auth per cluster aren't inventoried yet. Section 6 produces that inventory. |
| **KCP** | Not installed in the environment yet. An earlier trial predated CP support. |

### 2.2 Entry criteria for each CP cluster

| Requirement | Why it matters |
|---|---|
| **A KCP host that reaches every CP broker, the CP REST (MDS) endpoint, CP Schema Registry and the CC endpoints** | KCP scans over the Kafka Admin API and creates the link through REST. It runs inside the network, never from a laptop on the internet. |
| **A CP listener KCP can authenticate to with SCRAM, PLAIN or mTLS** | KCP's Kafka credentials support SCRAM, PLAIN, mTLS and unauthenticated TLS or plaintext. Kerberos (GSSAPI) and SASL/OAUTHBEARER aren't listed in v0.11.1. A Kerberos-only cluster needs a SCRAM or mTLS listener for KCP and the link. |
| **CP MDS REST reachable with Basic, bearer token or mTLS** | KCP creates the outbound link on CP through MDS REST. All three methods are supported. Bearer is the only place OAuth appears in KCP. |
| **CP 7.1.0 or later, Confluent Server brokers, Enterprise license** | Confluent documents all three for source-initiated links. They aren't supported on Community or Apache Kafka. |
| **Cluster Linking not disabled on the brokers** | `confluent.cluster.link.enable` defaults to `true` from CP 7.0.0. Check that no broker sets it to `false`; if one does, changing it is a rolling restart and goes in as a separate change. |
| **`password.encoder.secret` on brokers, for ZooKeeper clusters and clusters mid ZooKeeper to KRaft migration** | It encrypts the CC credentials the link stores on CP. Only KRaft clusters on CP 8.0 or later can leave it out. |
| **CC destination is Dedicated, or Enterprise with private networking** | Basic and Standard clusters can't be link destinations. A CP source behind a firewall uses a source-initiated link. |
| **CP brokers reach CC brokers on TCP 9092 over the private path** | The link opens from CP to CC and stays open. Firewalls must allow long-lived connections. |
| **Kafka 3.8 or later on CP brokers (CP 7.8+) for full consumer group detail** | Older brokers can't report group type. KCP then treats every group as classic. That's fine for classic groups and leaves KIP-848 groups unreported. |
| **Jolokia or Prometheus reachable from the KCP host** | KCP sizes the target from broker metrics. Without metrics we size by hand. |

### 2.3 Workarounds to avoid

- **Running KCP against CP from outside the network.** Credentials and the Admin API stay inside. If the KCP host can't reach the brokers, fix the network path, don't open the brokers.
- **Destination-initiated links from CC into the data center.** They need an inbound rule to every CP broker. Use source mode.
- **Using `kcp iac migration-infra generate` for an on-prem CP cluster.** The generated network assumes the source runs on AWS. For on-prem CP, use `kcp migration resources create` (section 8).
- **Applying `kcp iac` Terraform for topics or ACLs.** It would create a second owner next to the REST pipeline. Use the output as input to the YAML desired state.
- **Letting KCP and the REST pipeline both create the same topic.** The second writer fails or, worse, succeeds with different settings. Section 4.2 sets one owner per topic per phase.
- **Treating KCP's ACL output as the full access model.** CP clusters on RBAC hold most access in MDS role bindings, which KCP doesn't read.

## 3. What KCP does for a CP source

### 3.1 What changed since the earlier trial

| Release | Date (2026) | Change that matters for CP |
|---|---|---|
| v0.8.12 | 11 August | Direct-API migration engine (`kcp migrate`) added, hidden and in development. |
| v0.10.0-beta.1 | 24 September | Docs state CP support as an Apache Kafka source. `kcp report plan` accepts Apache Kafka and CP sources. Destination REST auth beyond SASL/PLAIN. KIP-848 group discovery. |
| v0.10.0 | 26 October | `kcp migrate` unhidden as `kcp migration resources`, with CP named as a source. `kcp create-asset` renamed to `kcp iac` with noun-verb sub-commands. `kcp iac acls` requires `--target-rest-endpoint`. |
| v0.11.0 | 2 November | Cutover commands moved under `kcp migration cutover`. Report plan recommendations made source-aware. |
| v0.11.1 | 12 November | Gateway cutover fixes. Nothing CP-specific. |

Scripts or notes from the earlier trial that use `kcp create-asset`, `kcp migrate`, `kcp migration execute` or `kcp migration lag-check` need the new names.

### 3.2 Command support

From KCP's source compatibility matrix. "Apache Kafka" in that matrix includes CP.

| Command | CP source | Use in this guide |
|---|---|---|
| `kcp discover` | No | Not used. MSK-only, it calls AWS APIs. |
| `kcp scan clusters --source-type apache-kafka` | Yes | Inventory of topics, ACLs, consumer groups and metrics. |
| `kcp scan schema-registry` | Yes | Subject inventory. |
| `kcp scan self-managed-connectors` | Not in the matrix | The command exists in the v0.11.1 command reference, but the compatibility matrix has no row for it. Run it in the sandbox against CP Connect before relying on it. |
| `kcp scan client-inventory` | No | MSK-only. Client inventory for CP comes from the CP side (section 6.2). |
| `kcp report plan` | Yes | Target type, sizing, networking, auth and data-migration approach per cluster. |
| `kcp report costs` | Not in the matrix | Treated as MSK-only. |
| `kcp iac topics generate` | Yes | Writes Terraform. Used as input to the YAML desired state, not applied. |
| `kcp iac schemas generate` | Yes | Schema migration assets. |
| `kcp iac acls kafka generate` | Yes | Writes Terraform plus an audit report. The audit report feeds the RBAC mapping. |
| `kcp iac connectors self-managed generate` | Yes | Connector assets for CC. |
| `kcp iac migration-infra generate` | AWS-hosted sources only | Not used for on-prem CP. |
| `kcp migration resources validate` / `create` | Yes, CP named as a source | Builds the source-initiated link and mirror topics through REST. |
| `kcp migration cutover lag-check` / `execute` | Only as `apache-kafka` | Gateway-based cutover. The cutover manifest rejects `confluent-platform` as a source type. See section 9. |
| `kcp ui` | Yes | Browse the scanned state. |

### 3.3 Which KCP method creates the link, and for which source

KCP has four ways to touch a migration, and only one of them builds a link from an on-prem CP cluster.

| Method | Creates the link | Creates mirror topics | Sources | Limits that matter for on-prem CP |
|---|---|---|---|---|
| **`kcp iac migration-infra generate`** (Terraform) | Yes, with the AWS network around it | No | MSK, and `apache-kafka` (including CP) hosted on AWS | All five topology types assume the source runs in an AWS VPC. Types 4 and 5 add a jump cluster; type 5 needs IAM auth (an IAM JAR for `apache-kafka` sources). Not usable on-prem. |
| **`kcp iac topics generate --mode mirror`** (Terraform) | No; takes an existing link name | Yes | MSK, `apache-kafka` | Needs a link built some other way. |
| **`kcp migration resources create`** (REST) | Yes, destination-initiated (default) or source-initiated | Yes, or new empty topics | MSK, `apache-kafka`, `confluent-platform`; target CC or CP | Source-initiated only for `confluent-platform`. No jump cluster, no MSK Serverless, no bidirectional links, no schemas or connectors. ACLs and service accounts only on a CC target. |
| **`kcp migration cutover`** (Gateway) | No; requires an existing link and mirrors | No | `msk`, `apache-kafka` | Rejects `confluent-platform` as a source type. Classic groups only on dynamic routes; no transactions or share groups on dynamic routes. Kerberos and OAUTHBEARER unavailable for KCP's own connections. |

For on-prem CP, the REST method is the only one that builds the link, and source mode is the only direction that avoids an inbound rule into the data center. A destination-initiated link needs CC to reach every CP broker. The KCP docs as of 2 December 2026 don't say whether `kcp migration cutover` works with a link that `migration resources` built in source mode. A cutover manifest would declare the same CP cluster as `apache-kafka`. Until that's documented, treat a Gateway cutover from CP as not supported and cut over with the CLI order in section 9.

One default to know: a link created by `migration resources` syncs offsets for all groups unless the manifest sets `groupFilters`. Confluent's own default selects no groups. Our manifests always set the filter.

### 3.4 How `kcp migration resources` builds a source-initiated link

KCP reads a manifest (`apiVersion: kcp.confluent.io/v1alpha1`, `kind: Migration`) and applies it through the CP and CC REST APIs. It's additive: missing resources are created, existing ones are reported and left alone, and nothing is changed, deleted or pruned. Drift is reported, never overwritten. A re-run after a partial failure is safe.

For a source-initiated link the manifest sets `spec.source.type: confluent-platform` and `spec.clusterLink.mode: source`. Source mode is refused for `msk` and `apache-kafka` source types, so a CP cluster must be declared as `confluent-platform`, not `apache-kafka`. The manifest uses these credential slots, each a path to a separate file:

| Slot | Family | What it is | Used for |
|---|---|---|---|
| `spec.source.credentials` | Kafka | Kafka credentials on CP | Reads the CP cluster ID only. |
| `spec.clusterLink.sourceRest.credentials` | REST | CP MDS REST credentials (Basic, bearer or mTLS) | KCP creates the outbound link object on CP. |
| `spec.clusterLink.destination.credentials` | Kafka | Kafka credentials on CC | The CP side of the link connects to CC. |
| `spec.target.clusterCredentials` | REST | CC cluster API key | KCP calls the CC Kafka REST v3 API for the link, topics and ACLs. |
| `spec.target.cloudCredentials` | REST | CC Cloud API key | Needed only when `spec.acls` is present. We don't use `spec.acls` (section 4.2). |

Manifest rules that affect us:

- `clusterLink.configs` rejects the keys KCP manages itself: `cluster.link.prefix`, `consumer.offset.sync.enable`, `consumer.offset.sync.ms`, `consumer.offset.group.filters`, `topic.config.sync.ms` and `link.prefix`. Set those through `clusterLink.prefix`, `clusterLink.consumerOffsetSync` and `clusterLink.topicConfigSync`.
- `clusterLink.prefix` can't change once the link exists.
- `topics.include` and `topics.exclude` are globs. Exclude wins. Internal topics (leading `_`) are skipped unless an include pattern itself starts with `_`.
- New topics take the target's default replication factor, not the source's.
- `User:*` and `User:ANONYMOUS` are skipped with a warning unless mapped.
- Bidirectional links are rejected. Use two unidirectional links if a reverse path is ever needed.

Start each manifest from the source-initiated example and the manifest reference on the KCP docs site for the installed version (`migration-assets/examples/source-initiated/`, `migration-assets/manifest-reference/`). Copy field names from there, not from this guide.

## 4. Which method owns each CC object

### 4.1 Terraform for infrastructure, REST for topics, RBAC and metadata

REST works for every object the platform team asked about. Each has a documented Confluent Cloud REST API, and the pipeline can manage it end to end. The condition is that the pipeline does what Terraform would otherwise do for us: read before write, compare fields, report drift and keep deletes in a separate approved path.

| Object | Owner | API | Endpoint and network path | Credential |
|---|---|---|---|---|
| **Environments, networks, PrivateLink, DNS, clusters, Schema Registry setup** | Terraform | CC control plane via the Confluent provider | `api.confluent.cloud`, public | Cloud API key of the Terraform service account |
| **Service accounts and identity pools** | REST pipeline | IAM v2 (`/iam/v2/service-accounts`, `/iam/v2/identity-providers/{id}/identity-pools`) | `api.confluent.cloud`, public | Cloud API key |
| **RBAC role bindings** | REST pipeline | IAM v2 (`/iam/v2/role-bindings`, scoped with a `crn_pattern`) | `api.confluent.cloud`, public | Cloud API key |
| **Topics and topic configs** | REST pipeline | Kafka REST v3 (`/kafka/v3/clusters/{cluster_id}/topics`, `.../configs`) | Cluster REST endpoint, private on a PrivateLink cluster | Cluster API key |
| **ACLs, where still needed** | REST pipeline | Kafka REST v3 (`/kafka/v3/clusters/{cluster_id}/acls`) | Cluster REST endpoint, private | Cluster API key |
| **Catalog tags and business metadata** | REST pipeline | Stream Catalog v1 (`/catalog/v1/types/tagdefs`, `/catalog/v1/entity/tags`, `/catalog/v1/types/businessmetadatadefs`, `/catalog/v1/entity/businessmetadata`) | Schema Registry endpoint, or the Stream Catalog URL when Schema Registry PrivateLink is on | Schema Registry API key or OAuth token |
| **Schemas** | Schema Linking for linked subjects, REST pipeline for the rest | Schema Registry REST | Schema Registry endpoint | Schema Registry API key |
| **Migration link and mirror topics** | KCP, for the life of the migration | Kafka REST v3 on CC, MDS REST on CP | Cluster REST endpoint, private | Cluster API key plus MDS credentials |

Network placement follows from the table. IAM v2 calls for role bindings and service accounts run from anywhere the pipeline runs. Topic, ACL and link calls need a runner with a route to the cluster's PrivateLink endpoint. Catalog calls go to the Stream Catalog URL, not the Schema Registry endpoint, when Schema Registry PrivateLink is enabled; Confluent documents that the Schema Registry endpoint doesn't work for tags and business metadata in that case.

> **Recommendation for the platform team:** keep the REST pipeline for topics, RBAC and metadata, and make it a reconciler, not a script of POSTs. To test: point the pipeline at a sandbox cluster with a YAML file of three topics, two role bindings and one tag. Run it twice, then change one topic config in the Console and run a read-only pass. Pass condition: the first run creates five objects and the tag, the second run makes no calls that write, and the read-only pass reports the one changed config without changing it.

### 4.2 One owner per object per phase

| Object | During migration | After promote |
|---|---|---|
| **Mirrored topic** | KCP creates it through the link. The REST pipeline must not create or alter it, because a mirror topic is read-only and its configs sync from CP. | The pipeline adds it to the YAML desired state with the settings it has on CC. The first reconcile must show no diff. From then on the pipeline owns it. |
| **New (non-mirrored) topic** | The REST pipeline creates it. KCP's manifest doesn't list it. | Unchanged. |
| **Migration cluster link** | KCP creates it. | Deleted with the Confluent CLI or REST once every wave on it is promoted. It never enters the desired state. |
| **Access** | The pipeline creates service accounts and role bindings before the wave. KCP's `spec.acls` and `spec.serviceAccounts` stay unset. | Unchanged. |
| **Catalog metadata** | The pipeline applies tags and business metadata once the topic exists on CC. | Unchanged. |

We leave `spec.acls` unset because the target access model is RBAC role bindings, which KCP can't create, and because ACLs written by KCP would sit outside the pipeline's desired state. KCP's ACL scan and the `kcp iac acls kafka generate` audit report are still the best input for the mapping in section 7.2.

### 4.3 What KCP doesn't do, and how we cover it

| Gap | Our approach |
|---|---|
| **RBAC role bindings in CP MDS** | KCP has no RBAC fields. We export role bindings from MDS REST (section 7.2), map each CP principal to a CC service account or identity pool, and create CC role bindings through IAM v2. |
| **Kerberos on CP** | No Kafka auth method for GSSAPI in v0.11.1. KCP and the link use a SCRAM or mTLS listener. Apps move to CC API keys, OAuth or mTLS identity pools as part of their config change. |
| **SASL/OAUTHBEARER to CP brokers** | Not a Kafka auth method in KCP. OAuth is supported only as a bearer token on REST, which covers MDS. |
| **Catalog tags and business metadata** | Not read or written by KCP. The REST pipeline applies them through the Stream Catalog API after the topic exists on CC. Tags inside schemas (data contracts) travel with the schema. |
| **Schemas and connectors in `migration resources`** | Not supported there. We use Schema Linking where schema IDs must stay the same, `kcp iac schemas generate` otherwise, and `kcp iac connectors self-managed generate` for connectors. |
| **Client inventory** | `kcp scan client-inventory` is MSK-only. We get producer and consumer principals from CP audit logs and the consumer group scan. |
| **Jump cluster (migration types 4 and 5)** | Not supported in `migration resources`. Not needed, because CP initiates the link itself. |
| **Target cluster and networking** | `migration resources` doesn't create them. Terraform does. |
| **Cost report** | `kcp report costs` isn't in the source matrix. We use `kcp report plan` and the metrics scan for sizing. |

### 4.4 Mixed waves: mirrored and new topics together

Each topic takes one path, chosen on the wave sheet before wave 1. Both paths land on the same CC cluster, and one wave can contain both.

| Mirror the topic when | Create it new when |
|---|---|
| Consumers must resume exactly where they stopped | Consumers can start fresh once the CP backlog drains |
| History matters: compacted entity topics, long retention, replay | Data is short-lived or can be rebuilt from the source system |
| Exactly-once or regulatory reporting needs an unbroken record | The topic should be renamed to `<domain>.<entity>.<event>` or repartitioned |
| Name and partition count can stay as they are | New configs or partition counts are wanted |
| Schema IDs must stay the same (Schema Linking) | New schema IDs on CC are acceptable |

Rules for mixing:

1. **One path per topic name.** If the REST pipeline creates a topic a later wave meant to mirror, the mirror create fails. Keep `auto.create.mirror.topics.enable=false` so nothing mirrors that a manifest doesn't name.
2. **KCP manifests list mirrored topics only.** A manifest has one `topics.mode`, and new topics come from the REST pipeline anyway.
3. **An app moves in the wave where all its topics are ready.** An app that reads a mirrored topic and writes a new one moves both sides in the same window.
4. **New topics carry no offsets.** A consumer group new to CC starts from `auto.offset.reset`. Drain the CP backlog first, or run the consumer against both clusters for a while and let the app dedupe.
5. **One link serves every wave, and KCP won't update it.** A later wave's manifest adds the missing mirror topics. The consumer offset group filter is a link config that KCP doesn't change once the link exists, so each wave updates it through Kafka REST or the CLI.
6. **The link outlives only the mirrored waves.** Delete it after the last mirrored wave is promoted. New-topic waves can continue without it.

> **Recommendation for the platform team:** prove the later-wave path before wave 2. To test: in the sandbox, run wave 1 with one topic and one group, then run a second manifest on the same link with one more topic and update the offset group filter. Pass condition: the dry run lists only the new mirror topic, the link config shows only the second group, and the first group's offsets on CC stop changing.

### 4.5 Every CP component and where it goes

KCP covers topics, offsets, Kafka ACLs, schemas and self-managed connectors. Everything else on a CP estate needs its own line in the wave plan.

| CP component | Path to CC | Owner | Covered by KCP |
|---|---|---|---|
| **Topic data, headers, timestamps** | Mirror topic, or new empty topic | KCP, REST pipeline | Yes |
| **Topic configs** | The link syncs only the topic configs on Confluent's synced list to mirror topics; others (for example `min.insync.replicas`) aren't synced. New topics take configs from the YAML. Review every config that isn't synced | Link, REST pipeline | Partly |
| **Consumer group offsets** | Link offset sync for mirrored topics. New topics have no offsets | Link | Yes |
| **Kafka ACLs** | Mapped into role bindings, ACL only where no role fits | REST pipeline | Read only |
| **MDS role bindings** | Exported from MDS, mapped to CC roles | REST pipeline | No |
| **App identities (SCRAM, LDAP, Kerberos, mTLS principals)** | One service account or identity pool per app; mTLS apps can use certificate identity pools | REST pipeline | Mapping only, for ACLs |
| **Human users and LDAP groups** | CC SSO with group mappings, not service accounts | Platform team | No |
| **Schemas and subject configs** | Schema Linking keeps IDs and contexts; otherwise `kcp iac schemas generate`. Confluent's Schema Linking docs don't say subject compatibility settings are copied, so compare them after linking | Platform team | Yes |
| **Client-side field encryption keys (if used)** | KEKs and DEKs must be reachable from CC clients before encrypted topics move | Security team | No |
| **Self-managed connectors** | Fully managed connector where one exists; custom connector or self-managed Connect pointed at CC otherwise | App teams | Config only |
| **Connector offsets** | Source connectors: set starting offsets on the CC connector through the offsets API. Sink connectors: not documented whether a managed connector picks up offsets synced for the CP connector's consumer group. Treat it as no and set offsets explicitly until the sandbox test proves otherwise | App teams | No |
| **Kafka Streams apps** | Mirror input topics; rebuild state from changelogs or reset. Mirror changelog topics only if the `application.id` stays the same | App teams | No |
| **ksqlDB queries** | Rewrite as Flink SQL on CC, or run on CC ksqlDB; internal topics aren't mirrored | App teams | No |
| **Flink jobs on CP (CMF)** | Rewrite for CC Flink; state isn't migrated | App teams | No |
| **Transactional and exactly-once producers** | New `transactional.id` state on CC; run KCP's transaction discovery before the wave | App teams | Discovery only |
| **Client quotas** | Re-create as CC client quotas where the cluster type supports them | Platform team | No |
| **REST Proxy clients** | Move to CC Kafka REST v3 or to native clients | App teams | No |
| **Replicator or MirrorMaker flows** | Retire, or re-point with Cluster Linking | Platform team | No |
| **Audit logs** | CC audit log is organization-level; re-point the SIEM feed | Security team | No |
| **Monitoring and alerting (JMX, Control Center)** | CC Metrics API into the existing monitoring stack; CC Console replaces Control Center | Platform team | No |
| **Internal topics (`_confluent-*`, `__consumer_offsets`, `_schemas`, Connect and Streams internals)** | Not mirrored. KCP skips names starting with `_` unless an include pattern starts with `_` | None | Skipped |

> **Recommendation for the platform team:** add a row to the wave sheet for every component in this table that exists on each CP cluster, with an owner and a wave. To test: before wave 1, check the CP cluster for connectors (`curl <connect-host>:8083/connectors`), Streams and ksqlDB internal topics (`-changelog`, `-repartition`, `_confluent-ksql-` prefixes in `kcp ui`), client quotas (`kafka-configs --describe --entity-type users,clients`) and REST Proxy hosts. Pass condition: each one found has an owner and a path on the wave sheet. For connectors, prove in the sandbox that a managed sink connector resumes from the right offset before any production connector moves.

## 5. Setup

### 5.1 Install KCP on the migration host

Use released binaries only. KCP's README warns against source builds for normal use. Pin the version so every run in a wave uses the same build.

```bash
# Pinned install. Use the version this guide was checked against unless a later one is approved.
curl -fsSL https://raw.githubusercontent.com/confluentinc/kcp/main/install.sh | KCP_VERSION=v0.11.1 sh
kcp version

# Check for a newer release without installing it
kcp update --check-only
```

Where hosts can't run the install script, use the image `confluentinc/kcp`. Binaries exist for Linux and macOS (amd64 and arm64) and Windows (amd64).

The host needs:

- TCP to every CP broker on the listener KCP will use.
- HTTPS to the CP REST (MDS) endpoint and CP Schema Registry.
- HTTPS to `api.confluent.cloud` and to the CC cluster's REST endpoint. On a PrivateLink cluster that REST endpoint is private, so the host needs the PrivateLink path.
- HTTP to Jolokia on each broker, or to the Prometheus server, for metrics.

> **Recommendation for the platform team:** run KCP from a dedicated host inside the data center with routes to both CP and the CC PrivateLink endpoints. The REST pipeline's runner for topic and ACL calls needs the same CC route. To test: from that host, `kafka-broker-api-versions --bootstrap-server <cp-broker>:<port> --command-config cp-kcp.properties` returns every broker, and `curl -s -o /dev/null -w '%{http_code}' -u <cc-api-key>:<secret> https://<cc-rest-endpoint>/kafka/v3/clusters` returns 200. Both must pass before the first scan.

### 5.2 Scan credentials file

`kcp scan` uses its own multi-cluster file. We write `apache-kafka-credentials.yaml` by hand, one entry per CP cluster, with exactly one `auth_method` sub-block each.

```yaml
# apache-kafka-credentials.yaml (scan format)
# Holds secrets. Generate it at run time from the vault, chmod 600, never commit it.
clusters:
  - id: cp-dc1                      # our name for the cluster; also the --cluster-id for iac commands
    bootstrap_servers:
      - cp-broker-01.<dc-domain>:9093
      - cp-broker-02.<dc-domain>:9093
    auth_method:
      sasl_scram:
        use: true
        username: kcp-scanner
        password: <from-vault>
        mechanism: SHA512           # KCP doesn't infer it. Set SHA256 or SHA512 to match the listener.
        ca_cert: /etc/kcp/cp-ca.pem # private CA. Without it KCP uses the system trust store.
    prometheus:
      url: http://<prometheus-host>:9090
  - id: cp-dc2
    bootstrap_servers:
      - cp-broker-01.<dc2-domain>:9093
    auth_method:
      tls:                          # mTLS listener; the block is named tls in the scan format
        use: true
        ca_cert: /etc/kcp/cp-ca.pem
        client_cert: /etc/kcp/kcp-client.pem
        client_key: /etc/kcp/kcp-client.key
```

Points from KCP's credentials reference:

- `sasl_scram` always connects over TLS.
- `sasl_plain` connects in plaintext unless `ca_cert` or `tls: true` is set. Always set one.
- `insecure_skip_tls_verify` applies to the Kafka connection only, not to Jolokia or Prometheus. Don't use it outside a sandbox.
- `unauthenticated_plaintext` is for test environments only.

The scanning principal needs read-only access: describe on the cluster, topics and groups, and describe on ACLs. It writes nothing on CP.

### 5.3 Migration credentials files

`kcp migration resources` uses a different format: one file per slot, one auth block per file, no `clusters:` list, no `auth_method:` wrapper and no `use:` flag. KCP rejects a scan-format file here with a hint.

```yaml
# cp-kafka-scram.yaml  (Kafka family: spec.source.credentials)
sasl_scram:
  username: kcp-migrator
  password: <from-vault>
  mechanism: SHA512
  ca_cert: /etc/kcp/cp-ca.pem       # also loaded into the link's truststore
```

```yaml
# cp-mds-mtls.yaml  (REST family: spec.clusterLink.sourceRest.credentials)
mtls:
  client_cert: /etc/kcp/kcp-mds-client.pem
  client_key: /etc/kcp/kcp-mds-client.key
  ca_cert: /etc/kcp/cp-ca.pem       # MDS is on the private CA
```

```yaml
# cc-cluster-key.yaml  (REST family: spec.target.clusterCredentials)
api_key: <cc-cluster-api-key>
api_secret: <from-vault>
```

The mTLS block in this format is named `mtls`, not `tls`. Field names inside each block follow the per-method example files on the KCP credentials page; check them against the installed version before the first run.

## 6. Assess

### 6.1 Scan each CP cluster

```bash
# Inventory plus 30 days of historical metrics from Prometheus
kcp scan clusters --source-type apache-kafka \
  --credentials-file apache-kafka-credentials.yaml \
  --state-file kcp-state.json \
  --metrics prometheus --metrics-range 30d

# No Prometheus: sample Jolokia live for an hour that includes peak traffic
kcp scan clusters --source-type apache-kafka \
  --credentials-file apache-kafka-credentials.yaml \
  --state-file kcp-state.json \
  --metrics jolokia --metrics-duration 1h --metrics-interval 10s

# Schema Registry and Connect
kcp scan schema-registry           # flags: kcp scan schema-registry --help
kcp scan self-managed-connectors   # flags: kcp scan self-managed-connectors --help

# Migration plan. First pass writes plan-inputs.yaml with the questions a scan can't answer.
kcp report plan --state-file kcp-state.json
# Answer plan-inputs.yaml, then re-run until no new questions appear.
kcp report plan --state-file kcp-state.json
```

Results merge into `kcp-state.json`. Keep one state file per migration and back it up after every scan. `kcp state version` shows its format version, and `kcp state upgrade` moves it to a new format when KCP is upgraded. `--skip-topics`, `--skip-acls` and `--skip-consumer-groups` narrow a re-scan.

### 6.2 Review the inventory

```bash
kcp ui
```

For each cluster, record on the wave sheet:

- Topics, partitions, retention and `cleanup.policy`.
- Consumer groups and their type. Only `classic` groups have full member detail. `consumer`, `share` and `streams` groups show as partial.
- ACLs, and the principals that have none (those hold RBAC role bindings).
- Producer and consumer principals per topic, from CP audit logs, since `scan client-inventory` doesn't cover CP.
- Peak ingress and egress from the metrics, for CC sizing and link throughput.
- Transactional producers. Run KCP's transaction discovery guide before any wave that includes exactly-once apps.

Done when every CP cluster has a scanned state file, a converged `plan.md`, and every topic has a path on the wave sheet: mirrored, created new, or retired.

## 7. Define the target state

Nothing in this section changes CC. It produces the YAML desired state for the REST pipeline and the KCP manifest for each wave.

### 7.1 Topics

```bash
# Terraform for new topics, used only as a reviewed list of names and configs
kcp iac topics generate --mode new --cc-type commercial \
  --source-type apache-kafka --cluster-id cp-dc1 \
  --state-file kcp-state.json \
  --target-cluster-id <lkc-id> --target-rest-endpoint https://<cc-rest-endpoint>:443 \
  --topics-include 'payments.*' --topics-exclude '*.dlq' \
  --output-dir generated/topics-new
```

Review rules:

1. **New topics go into the YAML desired state.** Translate the generated configs, then apply the review below. The pipeline creates them before the wave starts.
2. **Mirrored topics go into the KCP manifest only.** They enter the YAML after promote (section 4.2).
3. **Rename only on the new-topic path.** Mirror topics keep their CP name and partition count. Names that break `<domain>.<entity>.<event>` move as recorded exceptions.
4. **Check settings against our defaults.** Replication factor is fixed at 3 on CC and isn't configurable. Declare `min.insync.replicas=2` in the YAML for new topics and read it back after creation, since the link doesn't sync it for mirrors. Retention and compaction carry over from CP and are reviewed per topic.

### 7.2 RBAC and service accounts

The CC access model is built from two CP sources: Kafka ACLs from the KCP scan, and role bindings from MDS.

```bash
# KCP's ACL conversion with its audit report. Use the report as input; don't apply the Terraform.
kcp iac acls kafka generate --source-type apache-kafka --cluster-id cp-dc1 \
  --state-file kcp-state.json \
  --target-cluster-id <lkc-id> --target-rest-endpoint https://<cc-rest-endpoint>:443 \
  --output-dir generated/acls

# MDS role bindings for one principal, across all scopes. Run from the CP admin network.
curl -s --cert mds-admin.pem --key mds-admin.key --cacert cp-ca.pem \
  "https://<mds-host>:8090/security/1.0/lookup/rolebindings/principal/User:payments-app"

# Principals holding a role in a scope, to build the principal list
curl -s --cert mds-admin.pem --key mds-admin.key --cacert cp-ca.pem \
  -H 'Content-Type: application/json' \
  -d '{"clusters":{"kafka-cluster":"<cp-kafka-cluster-id>"}}' \
  "https://<mds-host>:8090/security/1.0/lookup/role/DeveloperWrite"
```

Mapping rules:

1. **One CC service account or identity pool per application.** CP principals map by application, not by person or team. mTLS apps map to a certificate identity pool, and the pool ID is the CC principal.
2. **Developer and resource roles map by name.** DeveloperRead, DeveloperWrite, DeveloperManage and ResourceOwner exist on both sides and keep their topic, group and prefix scope.
3. **Cluster and system admin roles don't map one to one.** CP SystemAdmin, ClusterAdmin, UserAdmin and SecurityAdmin are reviewed individually against CC's CloudClusterAdmin, EnvironmentAdmin and OrganizationAdmin. Default to the narrowest CC role.
4. **ACL-only principals get role bindings where a role covers the grant.** Keep a CC ACL only where no role fits, and record why.
5. **The output is YAML desired state.** Each binding records principal, role and `crn_pattern`. The pipeline creates it through `POST /iam/v2/role-bindings`.

> **Recommendation for the platform team:** run the mapping on one CP cluster that uses RBAC before wave 1. To test: compare KCP's ACL audit report with the MDS role binding export for the same principals. Pass condition: every CP principal with a role binding or an ACL appears exactly once in the CC desired state, and every principal with role bindings and no ACLs is listed, since KCP alone would have missed it.

### 7.3 Schemas and metadata

Linked topics use Schema Linking so schema IDs stay the same; the Schema Registry setup on CC is Terraform-owned. Subjects outside the link come from `kcp iac schemas generate`. Catalog tags and business metadata are defined in the YAML desired state, keyed by the topic's qualified name on CC, and applied by the pipeline after the topic exists.

## 8. Migrate with a source-initiated link

### 8.1 Build the manifest

One manifest per CP cluster per wave. It names the source (`type: confluent-platform`), the CC target, the link in source mode and the wave's topics in `mirror` mode. `spec.acls` and `spec.serviceAccounts` stay unset.

Set these on the link:

- `consumerOffsetSync.enable: true`, with `groupFilters` that list only the wave's groups as `INCLUDE`.
- `prefix: ""` unless a prefix is agreed. It can't change once the link exists.
- In `configs`, `auto.create.mirror.topics.enable: "false"` and `acl.sync.enable: "false"`. CP principals don't exist in CC, and nothing mirrors until a wave says so.

Credentials are file paths. The manifest in version control holds paths, and the files are written from the vault at run time.

> **Recommendation for the platform team:** confirm that KCP v0.11.1 accepts `auto.create.mirror.topics.enable` and `acl.sync.enable` in `clusterLink.configs`; they aren't in the reserved list, but the docs don't show them. To test: in the sandbox, write a manifest for one topic, run `kcp migration resources validate -f migration.yaml`, then `create --dry-run`, then `create`, and read the link config back with `confluent kafka link configuration list <link-name> --cluster <lkc-id>`. Pass condition: validate returns no errors, the dry run lists only the expected objects, both settings read back as `false` on the CC half of the link, and the CP half shows `link.mode=SOURCE`. Confluent documents that link configs live on the destination (CC) half of a source-initiated link; KCP's docs don't say how it places them.

### 8.2 Validate, preview, create

Impact: creates the link on CP and CC and starts copying data over the private path. Producers and consumers on CP are untouched.

```bash
# 1. Schema and reference checks. Fix every error before going on.
kcp migration resources validate -f migration.yaml

# 2. Show what would be created. Nothing changes.
kcp migration resources create -f migration.yaml --dry-run

# 3. Create. Existing objects are reported and left as they are.
kcp migration resources create -f migration.yaml
```

Attach the dry-run output to the change ticket. The real run must create exactly what the dry run listed.

### 8.3 Check the link from both sides

```bash
# CC side
confluent kafka link describe <link-name> --cluster <lkc-id>
confluent kafka mirror list --link <link-name> --cluster <lkc-id>

# CP side, from a CP admin host
kafka-cluster-links --list --bootstrap-server <cp-broker>:<port> \
  --command-config cp-admin.properties
```

Done when the link shows healthy on both sides, every mirror topic in the wave is `ACTIVE` with zero lag on every partition for 24 hours, and every group in the filter has committed offsets on CC.

### 8.4 Rollback

Before promote, delete the mirror topics on CC and the link if no other wave uses it. CP is untouched. `create` never deletes, so rollback is a manual step with the Confluent CLI or Kafka REST, not a KCP command.

## 9. Cut over

### 9.1 Mirrored topics

`kcp migration cutover` moves clients that connect through Confluent Gateway by changing the route. It accepts `msk` and `apache-kafka` sources only, and its docs don't cover a link built in source mode (section 3.3). We cut over with the Confluent CLI in the order below. `kcp migration cutover lag-check` is still useful as a second lag reading if it accepts the link.

Before the window, the REST pipeline must already have created the wave's service accounts, role bindings and new topics on CC, and apps must have their CC credentials staged.

1. Stop each consumer group of the wave on CP and confirm it has no members (`kafka-consumer-groups --describe --group <group>` against CP).
2. Wait two offset sync intervals and confirm the group's offsets on CC match CP.
3. Remove the group from the link's consumer offset filter, so the link stops overwriting offsets the consumer now commits on CC.
4. Start the consumer on CC. It resumes from the synced offsets on the mirror topic.
5. Stop every producer of the wave on CP and remove their CP write access.
6. Wait at least the producers' `delivery.timeout.ms`, then read the CP log-end offsets twice, 5 minutes apart. Continue only when they match and mirror lag is zero (`kcp migration cutover lag-check`, or `confluent kafka mirror describe`).
7. Promote: `confluent kafka mirror promote <topic> --link <link-name> --cluster <lkc-id>`. Wait until every topic shows `STOPPED`.
8. Start producers on CC.
9. Add the promoted topics to the YAML desired state and run the pipeline in read-only mode. Fix the YAML until it reports no diff, then run it normally. Apply the catalog metadata for those topics.

Promote is the point of no return. Before it, consumers can go back to CP and resume from their CP offsets. After it, we fix forward on CC.

### 9.2 New topics

Nothing is copied, so the order is a drain:

1. Stop the topic's producers on CP.
2. Let CP consumers drain to zero lag, then stop them.
3. Start producers on CC against the new topic.
4. Start consumers on CC with `auto.offset.reset=earliest`, so nothing written in step 3 is skipped.

The consumer outage lasts as long as the drain. Rollback before step 3 is restarting producers on CP.

> **Recommendation for the platform team:** decide whether apps reach CC through Confluent Gateway before using `kcp migration cutover execute`. To test: in the sandbox, read KCP's cutover overview and gateway limitations pages for the installed version, then run `kcp migration cutover lag-check` against a one-topic link and compare its result with `confluent kafka mirror describe`. Pass condition: both report the same lag. Do this before wave 1.

## 10. Failure modes

### 10.1 `kcp scan clusters` returns no ACLs or groups

The scanning principal lacks describe rights, or the cluster uses RBAC and holds access in MDS. Check the principal's grants. If the cluster is on RBAC, the empty ACL list is expected and the MDS export covers it.

### 10.2 Authentication fails against CP

Check `mechanism` on `sasl_scram`; KCP doesn't infer it. For TLS errors, check `ca_cert` points at the CP CA. A Kerberos-only listener can't be used: ask the CP team for a SCRAM or mTLS listener. If `migration resources` rejects a credentials file, check it's in the per-slot format (section 5.3), not the scan format.

### 10.3 `validate` rejects source mode

The manifest says `spec.source.type: apache-kafka`. Source-initiated links need `confluent-platform`.

### 10.4 `migration resources create` stops part way

Fix the cause and re-run. Objects already created are reported and left alone, so the second run only creates what's missing. Don't delete partial objects first unless the cause was a wrong value in one of them. A wrong value in an existing object isn't fixed by a re-run, because KCP never changes what exists.

### 10.5 Mirror create fails because the topic exists

The REST pipeline or an app created it. If it's empty and nobody writes to it, delete it on CC, remove it from the YAML, and re-run. If it has data, the topic moves to the new-topic path for this wave.

### 10.6 The pipeline reports drift on a mirror topic

A mirror topic's configs sync from CP, so the pipeline must not own it before promote. Remove it from the YAML until step 9 of the cutover.

### 10.7 Mirror lag won't reach zero

The usual causes are bandwidth between the data center and AWS, CP broker load, or one large partition. Don't open the window. Spread the first copy over several days or set a later start offset for topics that don't need full history.

### 10.8 Promote fails or hangs

Producers are already stopped, so the outage clock is running. Promote checks that there's no mirroring lag, config sync lag or consumer offset lag before it converts the topic, so it fails while any of those lag, which usually means the link is down. After promote the topic sits in `PENDING_STOPPED` until the final sync finishes. Promote has to roll back group offsets, which it can't while consumers on CC use a group that's still in the offset filter, so remove those groups first (section 9.1, step 3). If it still stays there, check the link's state-transition errors (Confluent's example is a link credential problem). `failover` forces `STOPPED`, but it drops promote's guarantees and some messages will be reprocessed, so use it only when the window can't wait. Don't delete the link while a topic is `PENDING_STOPPED`. If the link can't be restored in the window, restart producers on CP, move consumers back and close the window.

### 10.9 Catalog calls fail with 404 or 401 on a PrivateLink setup

Schema Registry PrivateLink is on and the pipeline is calling the Schema Registry endpoint. Use the Stream Catalog URL for tags and business metadata.

## 11. Open questions

| Question | Owner | Why it matters |
|---|---|---|
| **Version, metadata mode, listeners and auth of each CP cluster** | CP platform team | Sets which clusters can run a source-initiated link and which need a SCRAM or mTLS listener added. |
| **Is any CP cluster Kerberos-only?** | CP platform team | KCP can't authenticate to it without another listener. |
| **Which CP clusters use RBAC, and how many principals have no Kafka ACLs?** | CP platform team | Sets how much of the access model comes from the MDS export. |
| **Does the REST pipeline read before write, compare fields and report drift?** | Platform team | Without those, adopting promoted topics and re-running waves can overwrite or duplicate objects. |
| **Where does the pipeline's runner sit for Kafka REST calls?** | Platform team, network team | Topic and ACL calls need the PrivateLink path. |
| **Is Schema Registry PrivateLink enabled?** | Platform team | Decides whether catalog calls use the Stream Catalog URL. |
| **Private path from the data center to the CC PrivateLink endpoints, and its bandwidth** | Network team | The link, KCP host and apps all depend on it. Bandwidth sets how many topics a wave can mirror. |
| **Do apps reach CC through Confluent Gateway?** | Platform team | Decides whether `kcp migration cutover execute` is used or the CLI order in section 9. |
| **Is Prometheus or Jolokia available on the CP brokers?** | CP platform team | Without one, sizing is done by hand. |
| **Which KCP version is approved for the migration host?** | Platform team, security | KCP releases often and renamed commands twice in October. One pinned version per migration. |

## 12. Next steps

1. Platform team sets up the migration host with routes to CP, CP MDS, CP Schema Registry and the CC PrivateLink endpoints, and installs KCP v0.11.1.
2. CP platform team creates a read-only scanning principal on a SCRAM or mTLS listener for each CP cluster, and MDS credentials for KCP's link creation.
3. GoodLabs runs the scans and `kcp report plan` for every CP cluster and reviews the plan with the platform team.
4. Platform team exports MDS role bindings, and GoodLabs builds the RBAC mapping into YAML desired state (section 7.2).
5. Platform team confirms the REST pipeline passes the reconciler test in section 4.1.
6. GoodLabs builds a one-topic manifest in the sandbox and runs validate, dry run, create, mirror, consumer move, promote and pipeline adoption end to end, and records the timings in this guide.
7. App owners nominate the pilot topic group.
