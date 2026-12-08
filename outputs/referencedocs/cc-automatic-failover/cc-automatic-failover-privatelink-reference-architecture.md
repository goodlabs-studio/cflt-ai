**CONFLUENT CLOUD AUTOMATIC FAILOVER · PRIVATELINK**

# Automatic Failover over PrivateLink at a glance

Sriram Kannan, Confluent Professional Services · December 2026

Automatic Failover pairs two PrivateLink clusters in different regions over one bidirectional cluster link and fails them over with a single API call that the customer makes. The global bootstrap URL follows the active cluster. Clients follow it only when every client network can reach both regions.

## 1. Purpose and summary

Automatic Failover pairs two Dedicated or Enterprise clusters in different regions, keeps them in sync with a bidirectional cluster link, and promotes the secondary with one failover call [1]. Confluent documents it as Limited Availability and usable in production, except in AWS `us-west-2` and on clusters with more than 1,000 active consumer groups [1]. The OpenAPI specification still tags the switchover API Early Access [15]. This paper follows the tutorial's status, and the platform team should get the production status confirmed in writing before the section 7.9 gates. This paper covers the case where both clusters use PrivateLink. Confluent requires both endpoints to be the same networking type [1].

We recommend Automatic Failover for regional DR of stateless Kafka 4.0 clients that authenticate with a Global API key, OAuth or mTLS. Stateful applications join once their app team's state plan passes the pilot (section 4.4). Build it with the REST API. Prove it in non-production with a planned and an unplanned failover before any production client moves. Tier-1 means a workload whose recovery point or recovery time is set by regulation or a contract. The customer's risk or architecture board assigns the tier. Tier-1 workloads stay on manual Cluster Linking DR (section 9) until Confluent publishes a written RTO and the section 7.9 gates pass. Manual DR uses the same link rules, so moving to Automatic Failover later adds a pair to the existing link instead of rebuilding it.

Four points shape the design:

- One bidirectional link, one switchover pair and one endpoint pair give a single call that promotes the secondary, reverses replication and moves the global bootstrap URL [1][3].
- Confluent runs the clusters and the cluster link. The platform and network teams own the path from every client network to both regions [1].
- Kafka traffic flows over PrivateLink to the active cluster. Only the global URL lookup uses public DNS [1].
- An unplanned failover leaves unmirrored records on cluster A. Reading them back needs a Confluent Support allow-list, and RESTORE permanently deletes what wasn't copied off first [1]. Confluent describes the RPO and RTO as low but publishes no figures or SLA for either [1] (section 5.3).

The pair moves the data and the DNS answer, but clients follow only if their network can reach the other region. A client with no route or private DNS to region B resolves the global URL correctly after failover and then times out, and nothing in the pair's status shows it. Most of the build effort, and most of the risk, sits on the client side of PrivateLink (section 6).

![Figure 1](cc-automatic-failover-privatelink-reference-architecture-figures/architecture.png)

*Figure 1. Every component of Automatic Failover over PrivateLink. Clients look up the global URL over public DNS, follow the answer to the active cluster's private hostname, and connect over PrivateLink. The switchover pair, switchover endpoint and global URL live in Confluent's control plane, the bidirectional link and Schema Linking keep cluster B in step, and the platform team runs every failover as one call to the pair.*

### 1.1 Design rules

1. **Exactly one bidirectional link between cluster A and cluster B, and no other link on either member.** The link has the same name and link ID on both sides, `connection.mode=OUTBOUND` on both, and mirrors every topic, consumer offset and ACL [1]. Section 3.4 covers the rest of the estate.
2. **The link uses each cluster's own bootstrap, never the global URL.** Confluent warns that a global endpoint in a link configuration makes every topic fail [1].
3. **Clients use only the global URL.** No client config names a member cluster's own bootstrap [1].
4. **Every client network reaches both regions.** Each network needs a private path, private DNS and return routes to both regions' endpoints (section 6).
5. **Credentials work on both clusters.** Global API keys and OAuth are the documented client authentication methods [1], and Confluent has confirmed mTLS directly (section 4.3). Role bindings must be created on both clusters, because ACLs sync through the link and role bindings don't [1].
6. **Planned failover first.** Escalate to unplanned only after the threshold in section 5.2 is crossed, and accept the data loss that comes with it.
7. **No RESTORE until every record on cluster A is recovered, replayed or written off.** RESTORE truncates unmirrored data on cluster A, and the loss is permanent [1].
8. **Only configurations Confluent documents as supported, or confirms as supported, go above development.** Anything in section 3.2 marked Not supported or Not documented stays out of QA, pre-production and production until Confluent documents it or confirms it in writing.

Status labels used in this paper: **Supported** means documented. **Supported with conditions** means documented, with a stated condition. **Not supported** means Confluent documents a restriction or excludes the case. **Not documented** means Confluent is silent, so the case is blocked until Confluent confirms it in writing. **Supported (confirmed by Confluent)** means Confluent confirmed support directly, but the public documentation doesn't say so yet. Status was checked against the Confluent documentation on 2026-12-03.

| Topic | Type | Covered in |
|---|---|---|
| **Which applications are eligible** | Decision | 1.2, 3 |
| **How the components fit together** | Design | 2 |
| **Client routing, configuration, mTLS and stateful applications** | Design | 4 |
| **Steady state, failover, restore and failback** | Runbook | 5 |
| **Client network readiness** | Checklist | 6 |
| **Implementation path, pilot and production gates** | Runbook | 7 |
| **Failure modes** | Runbook | 8 |
| **Manual Cluster Linking DR** | Alternative | 9 |
| **Sources** | Reference | 12 |

Numbers in brackets, such as [1], refer to the documents listed in section 12. Statements marked as our inference, policy, method or recommendation, or as a pilot result, are Confluent Professional Services field guidance rather than documented product behavior.

### 1.2 Eligibility by application profile

This table decides which application profiles can use Automatic Failover. Each row gives the reason and the section that documents it. The "Conditions" column lists the work that stays manual.

| Application profile | Decision | Reason and conditions | Section |
|---|---|---|---|
| Stateless producer or consumer, Kafka client 4.0 or later, OAuth, Global API key or mTLS | Yes, with conditions | Global URL moves without a deploy. Conditions: role bindings on both clusters, a duplicate-tolerant design, network checks passed from the app's network | 4.2, 6 |
| Stateless producer or consumer on librdkafka (C/C++) | Yes, with conditions | Global API key or mTLS. C/C++ clients don't support OAuth [14]. Conditions as above | 4.2, 4.3 |
| JavaScript (Node.js) client | Yes, with conditions | Global API key only. OAuth for the Kafka client isn't confirmed | 4.2 |
| Stateless app on Kafka client older than 4.0 | No | Requires Kafka 4.0 clients. Stays on manual DR | 3.3 |
| REST API client (Kafka REST Proxy, HTTP produce or consume) | No | Excluded by the tutorial, which doesn't define "REST API clients" further. Stays on manual DR | 3.3 |
| mTLS client (Java or librdkafka, Kafka client 4.0 or later), with a certificate identity pool | Yes, with conditions | Supported, confirmed directly by Confluent (December 2026), not yet in the tutorial. Conditions: the identity pool's role bindings on both clusters, and the conditions in the first row | 4.3 |
| Client on a cluster-scoped API key | No | Cluster-scoped keys can't fail over. Move to a Global key, OAuth or mTLS | 3.3 |
| Kafka Streams, ksqlDB or Flink statements | Yes, with an app-owned state plan | The platform moves topics, offsets and ACLs. The app team owns state rebuild, redeploy and correctness, as it would under any Cluster Linking DR. Moves to the global URL once its plan passes the pilot | 4.4 |
| Fully managed connector | Yes, with conditions | Topics move, offsets don't. Offsets are retrieved through the connector offsets API and applied by hand on the other side | 10 |
| Any app that depends on Schema Registry | Yes, with conditions | Automatic Failover doesn't move schemas [1]. Schema Linking is reversed by hand [12], and every app depends on it. Conditions: the section 7.7 sequence is rehearsed | 7.7 |
| Workload that must recover unmirrored records from cluster A | Yes, with conditions | Needs a Support allow-list agreed before go-live. Without it, use manual DR, where the old primary is readable directly [5] | 5.4 |
| Workload in production in AWS `us-west-2` | No | Excluded during Limited Availability | 3.3 |
| Workload whose region policy prohibits public DNS lookups | No | The global URL needs a public DNS lookup. Use manual DR | 4.1 |
| Workload that needs transactions or exactly-once across failover | No | Cluster Linking doesn't carry transactions across failover | 3.3 |
| Subset of topics protected | No | The link must mirror every topic it manages. Use a dedicated pair or manual DR with topic filters | 3.3 |
| Tier-1 workload with a regulatory or contractual RTO or RPO | No, for now | No published RTO or RPO. Manual DR until Confluent publishes one | 9 |

Manual DR, in section 9, is the default for every row marked No.

## 2. Architecture and ownership

Figure 1 shows where each component below lives and how they connect.

### 2.1 What is deployed

| Component | Lives in | Built by | What it does |
|---|---|---|---|
| **Cluster A and cluster B** | Confluent's account, one Confluent Cloud network per region | Platform team requests, Confluent runs | Hold the data. Each is a PrivateLink service in its own region. |
| **Bidirectional cluster link `dr-link`** | One link object on each cluster | Platform team creates, Confluent runs | Mirrors every topic, consumer offset and ACL between the clusters [1][7]. Replication runs between the two Confluent Cloud networks and doesn't use the customer's client-side PrivateLink endpoints. The private networking page lists no customer network resources for a link between two privately networked clusters, and marks the older Network Link Service workflow as legacy [4]. The tutorial says the customer is "responsible for provisioning the cross-region network path between clusters", with client reachability as its example [1]. Neither page names the transport. The pilot proves the path when the link reaches an active state. |
| **Switchover pair (`sw-…`)** | Confluent control plane | Platform team | Records which member is active, and runs failover, restore and failback [3]. |
| **Switchover endpoint (`se-…`)** | Confluent control plane | Platform team | Pairs one PrivateLink endpoint on each cluster and supports the global URL [1][3]. |
| **Global bootstrap URL** | Public DNS | Built from the IDs | `glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092`. Resolves to the active cluster [1]. |
| **PrivateLink endpoints** | Customer cloud accounts | Platform team | The private entry point into each Confluent Cloud network [6]. |
| **Private DNS zones** | Customer cloud accounts | Platform team | Resolve each cluster's private DNS domain, shown on its Confluent Cloud network, to endpoint IPs [6]. |
| **Cross-region routes and firewall rules** | Customer cloud accounts | Network team | Let every client network reach both regions' endpoints (section 6). |

### 2.2 How the resources tie together

Each resource refers to the next by its Confluent Resource Name (CRN), the full path from organization down to the resource.

1. The pair names both clusters by CRN, for example `crn://confluent.cloud/organization=<org>/environment=<env>/cloud-cluster=<lkc>`, and records which one is active [1][3].
2. The pair is created on an existing link. The link must be bidirectional, with the same name and link ID on both clusters, and replicate all topics [1].
3. The endpoint names its parent pair by CRN. For each side it names a network CRN (`…/network=n-…`), or for Enterprise clusters an access point CRN with `type: private` [1][3]. The tutorial gives the access point form as `access-point=` in the CLI and `access_point_crn` in the REST API and Terraform [1].
4. The `sw-…` and `se-…` IDs come from the `id` field of the resources. The tutorial states that no CLI command, REST response or Terraform resource returns the global URL, so you build it from the IDs [1]. The tutorial doesn't describe how to read the access point CRN for an Enterprise cluster, or a per-side hostname from the endpoint. Confirm both in the pilot (section 7.8).

Reading the pair needs `EnvironmentOperator` or higher. The tutorial says a 403 RBAC error means the principal lacks permission to read switchover pairs, and that granting `EnvironmentOperator` fixes it [1].

### 2.3 How a client reaches the active cluster

1. The client resolves the global URL over public DNS. The answer leads to the active cluster [1]. Confluent doesn't document the records behind that answer (section 6.2).
2. The client resolves the cluster hostname it reaches, such as `lkc-abc12.l92v4.us-east-1.aws.confluent.cloud` for a Dedicated PrivateLink network, through its private DNS zone to the PrivateLink endpoint IPs [6].
3. The client connects to those IPs on port 9092 with the cluster hostname as the TLS server name (SNI). Proxies must pass SNI unchanged, because rewriting it breaks failover [1].
4. After authenticating, the client talks to the active cluster's brokers directly. It uses the global URL again only when it rebootstraps.

Every client network needs a path to both regions. The global URL follows the active member, so a client in region B needs region A's endpoint after a failover to A, and a client in region A needs region B's endpoint after a failover to B [1]. Section 6 covers the paths.

## 3. Fit, limits and prerequisites

### 3.1 Where the design fits

The design fits stateless producers and consumers on Kafka 4.0 clients in a supported region, with Global keys, OAuth or mTLS. Stateful applications fit once their app team's state plan passes the pilot (section 4.4). The eligibility table in section 1.2 gives the case-by-case decision. The design also fits teams already running manual Cluster Linking DR, because a pair can be added to an existing link that meets the prerequisites (section 9).

### 3.2 Not supported or not documented

These configurations are blocked for this design. Some look as if they should work because each part is documented on its own, but that doesn't make the combination supported.

| Configuration | Status | What Confluent documents | Do instead | Covered in |
|---|---|---|---|---|
| **Switchover pair without an endpoint pair** | Not documented | Every documented setup creates an endpoint pair for the global URL [1] | The endpoint pair, or manual DR where the public lookup isn't allowed | 4.1 |
| **A third cluster with its own link to or from a member** | Not supported | Members can't be the destination of another link, and a source-initiated link from a member to a third cluster is excluded [1]. See 3.4 | Keep the feed off the members, or use manual DR | 3.4 |
| **Recovering the lagged records from the stored offsets** | Supported with conditions | The tutorial's restore section points to the manual DR recovery steps, which use the failover offsets [1][5]. Recording the offsets every minute is a field recommendation, not documented product behavior | Store offsets in steady state (5.1). Agree the recovery path with Support before go-live | 5.4 |
| **Idempotent producer guarantees across a failover** | Not documented | No statement on producer sessions across a failover [1] | Design consumers to tolerate duplicates. Measure the rate (4.2) | 4.2 |

### 3.3 Limits that block the design or constrain it

| Case | Status | What Confluent states | Do instead |
|---|---|---|---|
| **Production in AWS `us-west-2`** | Not supported | Excluded from production use during Limited Availability [1] | Manual DR (section 9) |
| **Both Enterprise clusters in the same region** | Not supported | Bidirectional links on Enterprise clusters work only across regions [4] | Two regions |
| **One PrivateLink cluster and one public cluster** | Not supported | "Endpoint pairs must be matching networking type" [1] | Make both clusters private |
| **More than 1,000 active consumer groups** | Not supported | Not supported above the limit [1] | Split workloads across pairs, or manual DR |
| **Kafka client older than 4.0, or REST API clients** | Not supported | Clients must be Kafka 4.0 or later. REST API clients are excluded [1] | Upgrade the client library, or stay on manual DR |
| **Cluster-scoped API keys** | Not supported | "Cluster-scoped API keys cannot fail over" [1] | Global key, OAuth or mTLS |
| **Exactly-once pipelines across failover** | Not supported | The link doesn't support transactions and can leave hung transactions on failover [1] | At-least-once delivery with idempotent consumers |
| **Kafka Streams, ksqlDB, Flink, managed connectors** | Supported with conditions | Each is failed over by hand. State rebuild time counts toward RTO (section 4.4). Fully managed connector offsets aren't replicated. Self-managed connector offsets are, because they live in regular topics [1] | An app-owned state plan per component (section 4.4) |
| **Subset DR, where only some topics are protected** | Not supported | The link must replicate all topics it manages [1] | A dedicated pair, or manual DR with topic filters |
| **Every record recoverable with no vendor dependency** | Supported with conditions | Consumers can't read the passive cluster until Confluent Support allow-lists them [1] | Works if the allow-list is agreed in advance. Manual DR, where the old primary is readable directly [5], is the stronger option |

### 3.4 The standing link estate

Standardizing on Cluster Linking means many links run at once. The tutorial restricts the two members of a pair, not the rest of the estate.

**What the pair's members can't have.** Neither member can be the destination of any other link. Neither can have a second bidirectional link. Neither can be the source of a source-initiated link (`connection.mode=INBOUND` on the other cluster) to a third cluster, because that link stops whenever the member is passive [1]. In a pilot, a pair built with an extra link on a member went to `FAILED` with the message "Multiple Cluster Links exist" [1].

**What the tutorial doesn't address.** A destination-initiated link from a member to a third cluster is not named as allowed or excluded. Its source would be a member that goes passive during failover, and the mirror topics on the third cluster would then read from a passive cluster. Treat it as Not documented (section 3.2). A link between two clusters that aren't members isn't restricted by these rules. That reading is our inference from the prerequisites, which name only the pair's members. Confirm it with the Confluent product team before you build a second pair in the same estate.

**Topic names and prefixes.** The configuration key is `cluster.link.prefix`, which the mirror topics page also calls `link.prefix` in its prose [8]. The prefix can't be changed after the link is created. ACL sync and prefixing can't be enabled on the same link, and consumer group prefixing isn't allowed on bidirectional links [8]. The DR link syncs ACLs and is bidirectional, so the DR link can't use a prefix. The tutorial says nothing about a same-name topic already existing on cluster B, so treat cluster B as empty for any topic name the DR link will mirror (section 7.8).

**The practical pattern.** The pair's two clusters hold the DR link and nothing else from the estate. Migration waves and feeds run on clusters outside the pair, and they finish before pairing. A feed that must land in a protected workload uses a producer or a fully managed connector on a member. A cluster link can't do that, because any link into a member is a destination link. After pairing, no migration link can touch a member. For a link that must stay on a member, the choice is manual DR for that workload.

> **Recommendation for the platform team:** Keep the pair's members on the DR link only. Put each migration wave and each feed on a cluster outside the pair, and finish the waves before the pair is created. Run any feed into a protected topic through a producer or a managed connector. Revisit when Confluent documents whether a destination-initiated link from a member, or a link between two non-members, is supported alongside a pair. To test: in the pilot, build a non-member link next to the pair and confirm the pair reaches `READY_TO_FAILOVER`.

### 3.5 Conditions to check before any build

| Condition | Requirement | Ref |
|---|---|---|
| **Cluster type** | Dedicated or Enterprise on both sides, same organization. Confluent recommends sizing both identically, with the same CKUs [1] | [1] |
| **Regions** | Two regions on Confluent's private Cluster Linking list for their cloud. The lists cover AWS fully and Azure and Google Cloud in subsets. Not AWS `us-west-2` for production [1] | [1][4] |
| **Existing links** | Neither member is a link destination, has another bidirectional link, or is the source of a source-initiated link (3.4) | [1] |
| **Topics on cluster B** | Mirror topics take the source topic's name. Cluster B must be empty of producers and consumers at pairing [1] | [1][8] |
| **Secondary state** | No producers, consumers or active consumer groups on cluster B at pairing (section 7.5) [1] | [1] |
| **Clients** | Kafka 4.0 or later, Global keys, OAuth or mTLS (section 4.3), role bindings on both clusters | [1] |
| **BYOK** | If enabled, configured on both clusters before pairing [1] | [1] |
| **Billing** | Billing starts December 1, 2026. The docs give no price or formula (section 10) | [1] |

## 4. Client design

### 4.1 Client routing: global bootstrap or client-side cutover

| Criterion | Pair with endpoint pair (proposed) | Pair without endpoint pair |
|---|---|---|
| **Support status** | Documented | Not documented |
| **Client cutover on failover** | Automatic, through rebootstrap | App teams change `bootstrap.servers` and restart |
| **Public DNS lookup** | Required for `*.global.glb.confluent.cloud` [1] | None |
| **Client version** | Kafka 4.0 or later | No minimum stated in the manual DR tutorial |
| **Network work** | Both endpoints and both DNS zones from every client network | Same |

We recommend the endpoint pair. It's the only documented option that moves clients without a deployment. If the public lookup isn't allowed, don't run the pair without an endpoint pair, because that mode isn't documented. Use manual Cluster Linking DR (section 9), with both clusters' bootstraps in client configuration, so cutover is a configuration switch.

Whether the security team must approve a DNS forwarder depends on the resolvers each network uses, and the tutorial doesn't prescribe one. Don't approve a forwarder yet. Run the `dig` test in section 6 first, and approve only the records that test shows are needed.

### 4.2 Client configuration

Producers and consumers share the connection and recovery settings. Only the global URL appears in them.

Which apps can move depends on language and auth. The tutorial lists Java, librdkafka, Python, Go, .NET and JavaScript / Node.js as supported client libraries on Kafka 4.0 or later [1]. Their OAuth minimums come from the OAuth client pages [13][14]:

| Client | OAuth minimum (docs) | Usable under Automatic Failover |
|---|---|---|
| Java | Kafka client 4.1.0 for the client credential properties used below. 4.0.x uses JAAS options [13] | OAuth, Global key or mTLS |
| Python (confluent-kafka) | 2.0.0 | OAuth, Global key or mTLS |
| .NET (Confluent.Kafka) | 2.0.0 | OAuth, Global key or mTLS |
| Go (confluent-kafka-go) | 2.0.0, with librdkafka 1.9.2 | OAuth, Global key or mTLS |
| JavaScript (Node.js) | The OAuth page covers Schema Registry clients, not the Kafka client | Global key only, until OAuth for the Kafka client is confirmed |
| C/C++ (librdkafka) | Not supported. C/C++ clients "do not yet support OAuth" [14] | Global key or mTLS |

The Global key configuration for any supported client:

```properties
# The only bootstrap a client uses. Never a member cluster's own bootstrap
bootstrap.servers=glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092
# Global API key: organization-scoped, so it authenticates on both clusters. A cluster-scoped key can't follow a failover
security.protocol=SASL_SSL
sasl.mechanism=PLAIN
sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username='<GLOBAL_API_KEY>' password='<GLOBAL_API_SECRET>';
# Refresh cached metadata from the global URL after failover (the default on 4.0; set it anyway)
metadata.recovery.strategy=rebootstrap
# Producers have no group heartbeat. Without this they wait 5 minutes before rebootstrapping after an unplanned failover
metadata.recovery.rebootstrap.trigger.ms=30000
```

The OAuth variant replaces the three authentication lines and leaves the rest unchanged. The example is for Java on Kafka client 4.1 or later, using the client credential properties. Java on 4.0.x uses the JAAS options instead, as described in Confluent's Java OAuth client page (section 12) [13]. `extension_logicalCluster` is left out for a pair, as the tutorial requires [1].

```properties
# Java producers and consumers on Kafka client 4.1.0 or later
bootstrap.servers=glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092
security.protocol=SASL_SSL
sasl.mechanism=OAUTHBEARER
sasl.login.callback.handler.class=org.apache.kafka.common.security.oauthbearer.OAuthBearerLoginCallbackHandler
# Token endpoint. Also listed in the allowed.urls JVM property below
sasl.oauthbearer.token.endpoint.url=https://<idp-host>/oauth2/v1/token
# Client credentials as properties, not JAAS options (the JAAS options are deprecated from 4.1 [13])
sasl.oauthbearer.client.credentials.client.id=<OAUTH_CLIENT_ID>
sasl.oauthbearer.client.credentials.client.secret=<OAUTH_CLIENT_SECRET>
sasl.oauthbearer.scope=
# Identity pool only. No extension_logicalCluster, as the tutorial requires for a pair [1]
sasl.jaas.config=org.apache.kafka.common.security.oauthbearer.OAuthBearerLoginModule required extension_identityPoolId='<pool-id>';
metadata.recovery.strategy=rebootstrap
metadata.recovery.rebootstrap.trigger.ms=30000
```

Java clients on Kafka 4.0 and later must also list the token endpoint in a JVM system property. Without it the client fails at startup with a `ConfigException` [11][13]. The tutorial's OAuth example doesn't show this, so check it first when an OAuth client fails after the 4.0 upgrade:

```bash
# Same URL as sasl.oauthbearer.token.endpoint.url. It goes on the application's java command line
# (KAFKA_OPTS is read only by Kafka's own bin scripts, not by an application JVM)
java -Dorg.apache.kafka.sasl.oauthbearer.allowed.urls=https://<idp-host>/oauth2/v1/token -jar <your-app>.jar
```

Producers add durability, but no `transactional.id`, because the link doesn't carry transactions across failover [1].

```properties
acks=all
enable.idempotence=true
compression.type=lz4
# Long enough to outlast the rebootstrap trigger plus the failover, so in-flight sends retry onto cluster B
delivery.timeout.ms=120000
```

Consumers commit after processing, so offset sync resumes them near the last real commit [1].

```properties
# One group per application. The group needs role bindings on both clusters
group.id=payments-ledger-writer
enable.auto.commit=false
auto.offset.reset=earliest
```

As a JVM practice, cache DNS answers for seconds, not forever (`networkaddress.cache.ttl=5` in `java.security`), so a rebootstrap sees the new answer.

> **Recommendation for app teams:** Keep `enable.idempotence=true`. It removes duplicates from retries within one producer session. Confluent doesn't document what idempotence covers across a failover. Our inference is that a producer session belongs to one cluster, so a batch retried across the cut can land twice. Consumers that need exactly-once results deduplicate on a business key the application owns, such as payment ID plus event type. Offsets change at failover, so they can't be the key. To test: in the pilot, produce sequence-numbered records through a planned and an unplanned failover and count duplicates per partition. The DR plan states the measured rate.

### 4.3 mTLS clients (supported, confirmed by Confluent)

mTLS is a supported client authentication method for Automatic Failover. Confluent confirmed this directly in December 2026. The public tutorial hasn't caught up: on 2026-12-08 it still said clients must authenticate with OAuth or Global API keys [1]. Until the tutorial changes, the confirmation is the support record, so the platform team keeps it on file with the DR standard.

mTLS follows a failover because nothing in it is tied to one cluster. The client CA is uploaded once to the organization, and a certificate identity pool belongs to that CA, not to a cluster [9][10]. The same certificate therefore authenticates as the same identity pool principal on both clusters. In a pilot, an mTLS client on the global URL authenticated against the active cluster and followed a failover to the other cluster with no configuration change.

The condition is authorization. The identity pool needs its role bindings on both clusters, the same as any other principal, because role bindings don't sync over the link [1]. A pool bound only on cluster A authenticates on cluster B after failover and is then denied on every topic and group. Create the pool's bindings on both clusters when the pool is created, and check them before every failover call. A certificate can match the filters of more than one identity pool, and the client then gets the union of their permissions [9]. Every pool a certificate matches needs the same bindings on both clusters, or the client's access changes at failover.

mTLS has narrower scope than a Global key or OAuth [9]:

- Only Java and librdkafka-based Kafka clients (Python, Go, .NET, C/C++) use it. Schema Registry, ksqlDB, Flink and the Kafka REST APIs don't accept it, so an mTLS app still needs a Schema Registry credential (API key or OAuth).
- Both members must be a cluster type that supports mTLS: Dedicated on any cloud, or Enterprise on AWS or Azure.
- librdkafka clients need the signing CA in the client certificate chain, or the TLS handshake fails. A librdkafka client configured with both `SASL_SSL` and a client certificate fails the handshake once the organization has a CA.

The Java configuration keeps the shared settings from section 4.2 and replaces the three SASL lines with a keystore:

```properties
# Java producers and consumers. The only bootstrap a client uses
bootstrap.servers=glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092
# mTLS: TLS with a client certificate, no SASL
security.protocol=SSL
# Client certificate and key. The identity pool maps this certificate to the same principal on both clusters
ssl.keystore.location=/etc/kafka/secrets/<app>.client.keystore.p12
ssl.keystore.type=PKCS12
ssl.keystore.password=<keystore password>
ssl.key.password=<key password>
metadata.recovery.strategy=rebootstrap
metadata.recovery.rebootstrap.trigger.ms=30000
```

librdkafka-based clients use PEM files instead of a keystore:

```properties
# Python, Go, .NET and C/C++ clients on librdkafka
bootstrap.servers=glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092
security.protocol=SSL
# The chain in this file must include the signing CA, or the handshake fails [9]
ssl.certificate.location=/etc/kafka/secrets/<app>.client.chain.pem
ssl.key.location=/etc/kafka/secrets/<app>.client.key.pem
ssl.key.password=<key password>
# Same recovery settings as section 4.2
metadata.recovery.strategy=rebootstrap
metadata.recovery.rebootstrap.trigger.ms=30000
```

The producer and consumer settings in section 4.2 apply unchanged.

> **Recommendation for the platform team:** Record mTLS as supported for Automatic Failover in the DR standard, citing Confluent's direct confirmation (date and Confluent contact) because the tutorial doesn't list it yet. Ask Confluent for the confirmation in writing if it came by call, and for the date the tutorial will change. Enforce the both-cluster role binding rule for every certificate identity pool. To test: in the pilot, fail over and back with an mTLS client on Java and one on librdkafka (add Confluent's JavaScript client if any app uses mTLS on it, because the mTLS page names only Java and librdkafka clients), and confirm each authenticates and reads on both clusters with no configuration change. Revisit when the tutorial adds mTLS to the client authentication methods, and recheck its prerequisites before each environment promotion.

### 4.4 Stateful applications

This section applies to any Cluster Linking DR, manual or automatic. A cluster link replicates topics, committed offsets and ACLs. It doesn't replicate an application's state. Kafka Streams and ksqlDB state stores, Flink statement state, and anything held in application memory stay with the application, and none of it moves with a failover. An app that needs a plan under Automatic Failover needs the same plan under manual DR.

A stateless app resumes from its last synced offset. It reprocesses whatever it consumed after the last offset sync, and after an unplanned failover it never sees the records left unmirrored on cluster A. A stateful app (aggregations, windows, joins, deduplication) resumes on cluster B with state rebuilt from mirrored topics. Data, offsets and changelogs replicate separately and asynchronously, so after a failover the rebuilt state can sit ahead of or behind the resumed position, and aggregates can double-count or miss records. Transactions don't cross the link, so exactly-once becomes at-least-once across the switch [1]. These failures show up as wrong results, not errors.

One difference is specific to Automatic Failover. Applications can't run against the passive cluster of a pair, so a second Kafka Streams or ksqlDB instance can't run warm against the mirror topics there [1]. The app is re-run and reprocesses after failover, and its state rebuild time counts toward RTO [1].

The platform team provides mirrored topics with the same offsets (including changelog and repartition topics), synced consumer offsets and the failover itself. The app team solves the rest and documents it:

1. **State that can be rebuilt on cluster B.** Keep the full history the app needs on the mirrored input and changelog topics. The tutorial gives two ways: Tiered Storage, so the mirror topic holds all history, or compaction from the start with `min.compaction.lag.ms` and `max.compaction.lag.ms` set to keep the needed window uncompacted [1]. If an input topic has already lost history to retention, the state built from it loses that history too [1].
2. **Outputs that tolerate replay.** Idempotent or upsert sinks, keyed so a reprocessed record overwrites instead of adding. Nothing depends on exactly-once across the switch.
3. **A redeploy runbook.** How the Kafka Streams app, ksqlDB queries or Flink statements are started against the newly active cluster, by whom, and from which offsets [1].
4. **A measured rebuild time.** Measured in the pilot at production data volume and written into the app's RTO.

> **Recommendation for app teams:** Own the state plan for each stateful app, and treat it as a condition for any Cluster Linking DR, not only Automatic Failover. To test: in the non-production pilot, run an unplanned failover under load, time the rebuild, and compare the app's aggregates on cluster B against a known-good run over the same input. The app moves to the global URL once both pass. Until then it stays on manual DR with the same plan in progress.

## 5. Failover states and runbook

Every failover, restore and failback is one `POST` to `/switchover/v1/switchover-pairs/{sw}:failover` with a different body [1][3]. The call returns `202` and the pair moves to `UPDATING`, so the operation is asynchronous. A second failover while one runs returns `409` [3]. Body values are API member names, which don't change on failover: `primary` is always cluster A and `secondary` is always cluster B. The planned move looks like this:

```bash
# Planned move to cluster B. Fields sit under "spec", and failover_type is required on every call
curl -sS -X POST "https://api.confluent.cloud/switchover/v1/switchover-pairs/${SW}:failover" \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{"spec": {
        "environment_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'",
        "active_member": "secondary",
        "failover_type": "PLANNED"}}' | jq .
```

Read the state with `GET /switchover/v1/switchover-pairs/{sw}?environment=<pair-env-id>`. The `environment` parameter is required [15]. The phase is `status.phase`, and the reason for `FAILED` is in `status.conditions` [1][3]. `spec.first_active` keeps the original active member, so the pair has failed over when `spec.active_member` differs from it [15]. The API reference lists six phases [3]: `PROVISIONING`, `READY_TO_FAILOVER`, `UPDATING`, `READY_TO_RESTORE`, `FAILED` and `DEPROVISIONING`. The runbook matches on these values and logs any other value it sees. Our polling policy is every 30 seconds. Confluent documents no polling interval or maximum wait, so the timeouts in sections 5.2 and 5.4 are ours.

| Situation | Body | Result |
|---|---|---|
| **Planned move, cluster A healthy** | `failover_type: PLANNED`, `active_member: secondary` | Waits for lag and offsets to drain, then promotes cluster B. Fail back directly [1] |
| **Cluster A down** | `failover_type: UNPLANNED`, `active_member: secondary` | Promotes cluster B without waiting for lag to drain. Unmirrored records stay on cluster A. The pair waits for restore [1][3] |
| **Cluster A recovered after unplanned** | `failover_type: RESTORE` | Truncates unmirrored records on cluster A and makes it a mirror again. Permanent [1] |
| **Fail back** | `failover_type: PLANNED`, `active_member: primary` | Cluster A active again. Cluster B's topics revert to mirrors [1] |

**STATE 1 · STEADY STATE**

### 5.1 Steady state

The global URL resolves to cluster A, which is active. The link copies every topic, consumer offset and ACL to cluster B, which holds read-only mirror topics. Mirror lag is the number that matters here, because it's the data that stays behind on cluster A at an unplanned failover [1][5]. A new topic typically takes about five minutes to reach cluster B, because auto-create runs about every five minutes [1]. A topic created shortly before an outage may have no mirror at all.

![Figure 2](cc-automatic-failover-privatelink-reference-architecture-figures/state1.png)

*Figure 2. Steady state. Clients write to cluster A, and cluster B mirrors every topic, offset and ACL.*

Read per-partition lag on cluster B with `GET /kafka/v3/clusters/{lkc}/links/dr-link/mirrors/{topic}` [1][15]. The `mirror_lags` array carries `lag` and `last_source_fetch_offset` for each partition [5][15]. Alert on the Metrics API MaxLag value [1], and on `status.phase` leaving `READY_TO_FAILOVER`. Store the per-partition `last_source_fetch_offset` from that response every minute (section 5.4 explains why). Make topic configuration changes on the active cluster. Not every mirror topic property syncs, so apply validation settings and tags to both clusters through Terraform [1].

**STATE 2 · PLANNED FAILOVER**

### 5.2 Planned failover

The call waits for lag and offsets to drain, promotes cluster B and reverses the link [1]. Confluent describes this as the lower-risk path, one that should not involve data loss [1]. The global URL then resolves to cluster B, and clients rebootstrap to it.

![Figure 3](cc-automatic-failover-privatelink-reference-architecture-figures/state2.png)

*Figure 3. After a planned failover, cluster B is active, the link runs from B to A. The planned path waits for lag to drain and is designed not to lose data.*

1. Confirm the pair is in `READY_TO_FAILOVER` and every client network passed the section 6 checks against both regions. Wait at least one full consumer offset sync interval after the last committed offset before the call. The tutorial says this prevents duplicate processing [1].
2. Call failover with `failover_type: PLANNED` and `active_member: secondary`.
3. Poll `status.phase` until it's `READY_TO_FAILOVER` and `spec.active_member` is `secondary`.
4. Check that producers and consumers resumed on cluster B and that consumer lag is falling.

Rollback is a second planned call with `active_member: primary`.

**Escalation threshold (field recommendation, not a documented product value).** If the pair hasn't reached `READY_TO_FAILOVER` with cluster B active 15 minutes after the planned call, the incident commander decides whether to escalate. Escalation means an UNPLANNED call, which accepts the data loss and the restore steps in sections 5.3 and 5.4. The 15 minutes is a placeholder until the pilot measures the drain time. Confluent documents no drain-time estimate, and the tutorial says only that a planned failover waits for lag and offsets to drain. In the pilot, confirm that `lag` in `mirror_lags` reaches zero before the call completes.

**STATE 3 · UNPLANNED FAILOVER**

### 5.3 Unplanned failover

The call promotes cluster B without waiting for lag to drain, and leaves the pair waiting for restore [1][3]. Any record not mirrored at the moment of the outage isn't on cluster B [1].

![Figure 4](cc-automatic-failover-privatelink-reference-architecture-figures/state3.png)

*Figure 4. After an unplanned failover, cluster B takes writes without waiting for lag to drain, and records not yet mirrored stay behind on cluster A.*

**During the outage**

1. Call failover with `failover_type: UNPLANNED` and `active_member: secondary`, and confirm clients are on cluster B. Clients on the global URL follow without a configuration change [1].
2. Don't run RESTORE, and don't delete the cluster link. Deleting the link loses the failover offsets [5].
3. Take the per-partition `last_source_fetch_offset` values stored in steady state (section 5.1). They mark where cluster A's unmirrored records start, to within the capture interval.
4. Ask Confluent Support to allow-list the recovery consumers to read cluster A. The tutorial documents the allow-list, not the channel, severity or turnaround [1]. Agree that path before go-live (section 7.9).

Confluent describes the RPO and RTO as low, but publishes no figures and no SLA for either [1]. For planning, build an estimate from the parts the docs do describe. Our working estimate of RPO is the mirror lag at the moment of the outage (MaxLag), plus any topic created in roughly the five minutes before it. That number moves: lag rises with producer throughput and link load, so the RPO at the time of a real outage can be well above the steady-state figure. Clients add their own time. A consumer group detects the change through its rebalance heartbeat, typically within about a minute according to the tutorial [1], and a producer waits for `metadata.recovery.rebootstrap.trigger.ms`, which defaults to five minutes [1]. Section 4.2 sets that value to 30 seconds. For the data side of an unplanned failover, the tutorial gives only an order of magnitude, about 50 seconds plus one second per topic, so roughly 9 minutes for 500 topics [1]. That sizes the runbook. It isn't a commitment, and it covers only the failover call. End-to-end RTO also includes the time to detect the outage and decide to fail over, client rebootstrap and DNS caching, the Schema Registry steps in section 7.7, and state rebuild for stateful apps (section 4.4). The pilot measures both RTO and RPO (section 7.8), but a non-production result shows what the design achieved under pilot conditions, not what production will achieve. Until then, don't tier an application on a recovery time.

The planned path has no published drain estimate. Its duration depends on how long consumer lag takes to drain and on the number of consumer groups [1]. The 15-minute threshold in 5.2 is a placeholder until the pilot measures it.

**STATE 4 · RECOVER, RESTORE, FAIL BACK**

### 5.4 Recovery, restore and failback

RESTORE makes cluster A a mirror again by truncating every record it holds that cluster B doesn't [1]. The tutorial's restore section says to recover the lagged data first, and to check that the restore won't truncate into tiered storage [1]. Both steps need consumers on cluster A, which is passive, so both need the Support allow-list.

The last-source-fetch offset is the recovery starting point. The tutorial's restore section points to the manual DR recovery steps, which use the failover offsets from `mirror_lags` [1][5]. The tutorial doesn't describe a separate method for Automatic Failover, and the steady-state capture is our addition. The access method isn't documented in more detail: the tutorial doesn't say how long the allow-list lasts, what closes it, or whether principals can be approved in advance (gate 5 in section 7.9).

Plan the incident as if the allow-list has no fixed turnaround. The pair stays on cluster B, and stateless apps keep running there. Our rule for this gap: RESTORE doesn't run until the recovery owner has signed off that every partition is recovered, replayed or written off. If the allow-list closes first, don't run RESTORE. The unmirrored records stay on cluster A until access returns. How long the pair can wait in `READY_TO_RESTORE` isn't documented, so test it in the pilot.

![Figure 5](cc-automatic-failover-privatelink-reference-architecture-figures/state4.png)

*Figure 5. Recover the lag from cluster A, restore it as a mirror, then fail back with a planned call.*

**When cluster A is back**

1. Once Support confirms the allow-list, point a recovery consumer at cluster A's own bootstrap, not the global URL. Reset its offsets to the recorded offsets [5]. Explicit partition assignment is our method, so the consumer group's own commits aren't touched.
2. Write the recovered records to a holding topic on cluster B, named `dr.recovery.<topic>` as in Figure 5, or to object storage. Never write them into live topics. Choose the holding topic when the records must replay through Kafka with keys and order intact, and fit cluster B's retention. Choose object storage when records must outlive topic retention, when audit requires it, or when the volume would strain cluster B. The link mirrors the active cluster's topics back to A, so the holding topic reaches A within about five minutes [1]. Whether that copy collides with RESTORE isn't documented. To test: during the pilot's unplanned failover, create `dr.recovery.<topic>`, confirm it appears on A, run RESTORE, and check both clusters. Until that passes, use object storage.
3. Reconcile per application. Replay the records that the application can apply twice with the same result. Deduplicate the rest, and send anything else to manual review. A record counts as idempotent when the application's handler, run twice against a non-production copy of its state, leaves the same end state. That test is ours, not a Confluent term. Record what was recovered, replayed and dropped for the audit trail.
4. Check counts per partition against the recorded offset ranges. Before RESTORE, list the topics on cluster A that use tiered storage. A restore that truncates into tiered storage leaves the topic in `PENDING_RESTORE_MIRROR` and requires a delete and recreate [1]. Recreating a topic deletes its data on cluster A, so do this only after step 2 for that topic. Confluent documents no field or endpoint that reports tiered storage status before RESTORE (section 7.8).
5. Call failover with `failover_type: RESTORE`, and poll `phase` until it returns to `READY_TO_FAILOVER`.
6. Fail back with a planned call and `active_member: primary`.

> **Recommendation for the platform team:** Store `last_source_fetch_offset` every minute in steady state, so the outage runbook starts from recorded values and doesn't depend on a read during the outage. The capture interval means a recorded value can be up to a minute stale, so records after it are read and deduplicated. To test: in the pilot, compare the stored offset with the offset seen at an unplanned failover, and confirm the stored value sits at or before the first unmirrored record. Revisit when Confluent documents the offset method for Automatic Failover, or confirms it in writing.

## 6. Client network readiness

This is the work most likely to be missing, because most estates reach each cluster only from its own region today. Confluent places the cross-region path with the customer [1]. Every network reaches both regions because the global URL follows the active member (section 2.3).

### 6.1 Documented options for the path to the other region

Each client network needs a path to the endpoint of the region it isn't in. The documented requirement is only that the path exists. The tutorial's example is that clients in region A must be able to reach the Private Link or Private Service Connect endpoint in region B [1]. Customer network design, such as route tables, CIDR plans and firewall rules, is the customer's. This paper doesn't prescribe it.

| Cloud | Option | What the docs say | Status |
|---|---|---|---|
| AWS | Endpoint per region in each client VPC | Confluent documents PrivateLink endpoints for the VPC's own region. "Cross-region AWS PrivateLink Attachment Connections are not supported" [6] | Not supported as a cross-region attachment connection [6]. Use a same-region endpoint in each region's VPCs, or the routed path below |
| AWS | Routed path to region B's endpoint, through peering or Transit Gateway to the region B VPC that holds the endpoint | The tutorial places the cross-region path with the customer [1]. | Documented requirement, customer design |
| Azure | Private Link endpoint per region, or routed path | Supported for Cluster Linking in a subset of regions [4] | This paper gives AWS steps only. Read the Azure networking pages before building |
| Google Cloud | Private Service Connect endpoint per region, or routed path | Supported for Cluster Linking in a subset of regions [4] | This paper gives AWS steps only. Read the Google Cloud networking pages before building |

Run every check below from one host in every client network, against both regions' endpoints, in both directions. A network passes only when every check passes against both regions. The commands use AWS PrivateLink. Azure and Google Cloud teams need their own endpoint and DNS steps before they build.

| Item | Why it matters | How to check from each client network | Pass when |
|---|---|---|---|
| **Endpoints in both regions, on 9092 and 443, through the security groups or NSGs** | Clients time out after failover even though DNS is right | `nc -vz <cluster-A-bootstrap> 9092` and `nc -vz <cluster-B-bootstrap> 9092`, plus port 443 for each | Every connect succeeds from every network |
| **Return routes from the endpoint network to the client CIDRs** | One-way routing looks right and still fails | Repeat the `nc` test from a region B network to the region A endpoint, then compare route tables in both directions | Connects succeed in both directions |
| **Both clusters' private DNS zones (the DNS domain shown on each Confluent Cloud network) linked to every client network, including on-premises resolvers** | The global URL's answer can't be turned into an IP | `dig <cluster-A-bootstrap>` and `dig <cluster-B-bootstrap>` | Each returns endpoint IPs in its own region |
| **Zonal broker records, not only the bootstrap** | Bootstrap connects, then produce and fetch fail. The AWS PrivateLink page says broker names from metadata aren't static [6] | `kafka-broker-api-versions.sh` against each cluster, with the client's configuration | Every broker the cluster reports answers |
| **Proxies and TLS inspection pass SNI unchanged** | Rewriting SNI breaks failover [1] | `openssl s_client -connect <host>:9092 -servername <host>` | Shows a Confluent certificate for the host |
| **Resolvers resolve `*.global.glb.confluent.cloud` over public DNS** | Clients can't bootstrap at all | `dig glkc-<sw>-<se>.global.glb.confluent.cloud` | Returns an answer that resolves to the active cluster's endpoint IPs |
| **No overlapping CIDRs between client networks and either region's endpoint network** | Routes can't be added | Network team review | Written sign-off per network |

### 6.2 DNS resolution mode and the global URL

Console access proves only that admin workstations, often through a web proxy, reach Confluent's public services. It says nothing about application subnets. The stronger signal is the DNS resolution mode each Confluent Cloud network was created with. With public resolution, the Global DNS Resolver removes the `glb` label from a cluster's GLB hostname and returns a CNAME to it [6]. That the global URL follows the same path is our inference. With private resolution, only non-GLB endpoints are advertised [6]. The global URL is a GLB name, so it may not resolve from such a network. Confluent doesn't document this for the global URL. Check each network's resolution mode before the pair is created. Treat a private-resolution network as blocked for the global URL until Confluent confirms it in writing.

> **Recommendation for the network team:** Run the checks above before the pair is created, and again after any network change. To test: every check passes from every network against both regions. Any network that fails loses Kafka after failover, so its applications don't move to the global URL until it passes.

## 7. Implementation path and production gates

The phases run identity first, then the link, then the pair, then the endpoint pair, then the non-production pilot, then production cutover. Phases 0 to 6 run in non-production first. No production client moves to the global URL until the pilot has passed and the gates in section 7.9 are met.

Phases 0 to 6 use REST calls with the Cloud API key from phase 0, except the phase 3 link create, which uses the link's Global key from phase 2. Terraform also manages the pair, the endpoint and the cluster link (section 10). Terraform can't trigger failover, restore or failback [1][16]. The Schema Linking exporter in 7.7 is also available through REST, and the CLI needs a logged-in session.

| Phase | Goal | Production impact | Rollback |
|---|---|---|---|
| **0** | Admin service account and Cloud API key | None | Delete the key and the service account |
| **1** | Read cluster endpoints, prove private reachability | None, read-only | Nothing to roll back |
| **2** | Link identity: service account, role bindings, Global API key | None | Delete the key, the role bindings and the service account |
| **3** | Bidirectional cluster link | Adds replication reads on cluster A and creates a mirror of every topic on cluster B. Producers are unaffected | Remove the mirror topics on cluster B, then delete the link on both clusters (7.4 step 5) |
| **4** | Switchover pair | None to clients. Cluster B must have no clients connected | Delete the pair. The link keeps running |
| **5** | Endpoint pair and global URL (skip only where section 4.1 allows manual DR) | None until a client uses the URL | Delete the endpoint |
| **6** | Non-production pilot: schemas, client access, planned and unplanned failover | Non-production only | Planned failback. Apps revert to their cluster bootstrap |
| **7** | Production cutover, app by app, after the section 7.9 gates | Rolling restart of each app onto the global URL and its Global key | Revert the app to its cluster bootstrap and old key. Keep the old key until the app proves the new one |

The admin host needs internet access to `api.confluent.cloud`, and a private path with private DNS to both clusters' REST endpoints. Phase 3 calls those endpoints to create the link [1][4]. Run the phase 1 check from this host first.

### 7.1 Phase 0: admin credential

The tutorial's REST path needs a Cloud API key with the Cloud Resource Management or Global scope, on a service account with `OrganizationAdmin` or `EnvironmentAdmin` [1]. The OpenAPI spec lists Cloud API key, Global API key and STS token as accepted schemes for `:failover` [15]. The tutorial names only the Cloud API key form, and states that the Limited Availability pair and failover API doesn't support OAuth [1], so don't plan on STS tokens for these calls. Get written confirmation from the Confluent product team on which key types can fail over and the minimum role before the section 7.9 gates. Until then, use a Cloud API key on a service account with an `EnvironmentAdmin` binding on the pair's environment. Rotate it every 90 days (our policy). Keep it in the vault, and let only the on-call platform engineer and incident automation hold it.

Done when the key lists environments through `GET /org/v2/environments`.

### 7.2 Phase 1: cluster endpoints and reachability

Read each cluster's endpoints and network ID from `GET /cmk/v2/clusters/{lkc}?environment=<env-id>`. The `endpoints` map holds `kafka_bootstrap_endpoint` and `http_endpoint` for each access point [15]. Then call each private REST endpoint without credentials from the admin host. Done when both return 401. A timeout or DNS error means the admin host has no private path to that cluster.

### 7.3 Phase 2: link identity

Create `dr-link-sa` with `CloudClusterAdmin` on both clusters, and create a Global API key for it [1]. On cluster B, the link identity must be able to list and describe every topic and mirror topic. The tutorial says the link identity must have `LIST` and `DESCRIBE` on all topics and mirror topics [1]. Store the secret in the vault as soon as it's returned.

OAuth is also supported for the link identity, and Confluent's tutorial uses it [1]. To use it, grant `CloudClusterAdmin` on both clusters to an identity pool, then replace the SASL lines in the section 7.4 link config with the tutorial's OAuth link block: `OAuthBearerLoginModule` with `clientId`, `clientSecret` and `extension_identityPoolId` in `sasl.jaas.config`, repeated with the `local.` prefix, and without `extension_logicalCluster` [1]. The section 4.2 client block isn't a link config.

We recommend the Global API key for the link. The link runs in Confluent's account. Confluent doesn't document whether an identity provider reachable only over the private network works for a cluster link. The key removes that dependency from a failover. The cost is a secret to rotate, under the Terraform rule in section 10.

> **Recommendation for the platform team:** Accept the Global API key for link credentials. Revisit when Confluent documents whether a private-only identity provider is reachable from a cluster link, or confirms it in writing. Until then, OAuth for the link is a choice to test in the pilot, not a default.

Done when both role bindings exist, the Global key authenticates against both private REST endpoints, and neither cluster lists any existing link.

### 7.4 Phase 3: bidirectional cluster link

Create `dr-link` on cluster A first, with its remote bootstrap set to cluster B's PrivateLink bootstrap. Only after that succeeds, create it on cluster B, pointing back at cluster A. The tutorial says that if you create both sides simultaneously they can end up with different link IDs, and the pair then moves to `FAILED` [1]. The private networking page says the same commands work with private networking as with public networking [4].

The config file is the same for both directions. The heredoc below expands the placeholders from the environment. Export the Global key from the vault first, not from a typed value in shell history.

```bash
# Export the Global key from the vault, not from a typed value in shell history
export CL_API_KEY='<GLOBAL_KEY_ID>'
export CL_API_KEY_SECRET='<GLOBAL_KEY_SECRET>'

# dr-link.config: one file for both directions. The Global key authenticates on both clusters
cat > dr-link.config <<EOF
# Lines starting with # are skipped by the jq step below
link.mode=BIDIRECTIONAL
# Explicit even though OUTBOUND is the default. Automatic Failover requires it on both clusters
connection.mode=OUTBOUND
# Mirror every current and future topic. Automatic Failover requires all topics
auto.create.mirror.topics.enable=true
auto.create.mirror.topics.filters={"topicFilters": [{"name": "*","patternType": "LITERAL","filterType": "INCLUDE"}]}
# Topic config, consumer offsets and ACLs sync on the tutorial's one-second interval
topic.config.sync.ms=1000
consumer.offset.sync.enable=true
consumer.offset.sync.ms=1000
consumer.offset.group.filters={"groupFilters": [{"name": "*","patternType": "LITERAL","filterType": "INCLUDE","topicTypes": ["LOCAL_MIRROR"]}]}
acl.sync.enable=true
acl.sync.ms=1000
acl.filters={"aclFilters": [{"resourceFilter": {"resourceType": "any", "patternType": "any"}, "accessFilter": {"operation": "any", "permissionType": "any"}}]}
# RBAC role bindings don't sync, so create those on both clusters
security.protocol=SASL_SSL
sasl.mechanism=PLAIN
sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username="$CL_API_KEY" password="$CL_API_KEY_SECRET";
local.security.protocol=SASL_SSL
local.sasl.mechanism=PLAIN
local.sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username="$CL_API_KEY" password="$CL_API_KEY_SECRET";
EOF
```

The REST create call needs the config as a JSON array. The jq step builds that array from the file and appends the remote bootstrap, so the same file works on both sides. The tutorial splices the array as text instead [1]. Building it in jq avoids the `${CONFIGS_JSON%]}` splice.

```bash
# Build the configs array from the file, and add the remote bootstrap to it
CONFIGS_JSON=$(jq -c -Rn --arg bs "$SECONDARY_PL_BOOTSTRAP" '
  [inputs | select(length > 0 and (startswith("#") | not))
          | capture("^(?<name>[^=]+)=(?<value>.*)$") | {name: .name, value: .value}]
  + [{name: "bootstrap.servers", value: $bs}]' dr-link.config)

# Create the link on cluster A, pointing at cluster B's PrivateLink bootstrap
jq -n --arg remote "$SECONDARY_LKC" --argjson configs "$CONFIGS_JSON" \
  '{remote_cluster_id: $remote, configs: $configs}' |
curl -sS "https://$PRIMARY_REST_ENDPOINT/kafka/v3/clusters/$PRIMARY_LKC/links?link_name=dr-link" -X POST \
  -u "$CL_API_KEY:$CL_API_KEY_SECRET" -H "Content-Type: application/json" -d @- | jq .
```

Repeat both commands on cluster B with the remote values swapped: `$PRIMARY_PL_BOOTSTRAP` as the bootstrap, `$PRIMARY_LKC` as the remote cluster, and `$SECONDARY_REST_ENDPOINT` and `$SECONDARY_LKC` as the target. Done when both clusters return the link with the same `cluster_link_id` and an active state [1]. Compare `cluster_link_id`, not `link_id`, because the spec marks `link_id` deprecated in list responses [15]. Then delete `dr-link.config`: it holds the Global key secret in plain text.

**If the IDs differ, or the pair goes to `FAILED`.** Confluent documents no in-place repair, but it does document the delete steps. Our procedure, to run in non-production first:

1. Read the pair's `status.conditions` and confirm the cause.
2. Delete the endpoint, then the pair. The tutorial documents that order [1].
3. Store the `last_source_fetch_offset` values for every mirror topic on cluster B. Deleting a link deletes the history of stopped mirror topics [7].
4. Remove the mirror topics on cluster B. A link with mirror topics attached can't be deleted [7]. Turn off `auto.create.mirror.topics.enable` first, because a deleted mirror is recreated while its source topic exists [8]. Then promote or delete each mirror topic.
5. Delete the link on each cluster: `confluent kafka link delete dr-link --cluster <lkc> --environment <env>`, or `DELETE /kafka/v3/clusters/{lkc}/links/dr-link` [7][15]. A bidirectional link has to be deleted on both sides [7].
6. Recreate the link in the order above, then recreate the pair (section 7.5).

In production, a link that won't delete is the case in section 8.3, and the procedure stops there.

### 7.5 Phase 4: switchover pair

Confirm nothing is connected to cluster B, using the checks below. Then create the pair.

The tutorial's condition is no producers or consumers connected and no active consumer groups on the secondary. Otherwise, mirror topics can enter `PENDING_STOPPED` [1]. The tutorial doesn't define an active group state, so this paper uses the REST group `state` field: `PREPARING_REBALANCE`, `COMPLETING_REBALANCE`, `ASSIGNING`, `RECONCILING` and `STABLE` count as active [15]. List the groups with `GET /kafka/v3/clusters/{lkc}/consumer-groups` on cluster B, read each `state`, and expect none active. Producers have no documented list call, so the producer check uses cluster B's bytes-received metric in the Metrics API, expecting zero over the 30 minutes before pairing. That check is a field proxy, not a documented product check. The platform team lead signs off, and the sign-off goes in the change record.

```bash
curl -sS -X POST "https://api.confluent.cloud/switchover/v1/switchover-pairs" \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{"spec": {"display_name": "dr-pair",
        "environment_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'",
        "members": [
          {"name": "primary",   "member_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PRIMARY_ENV"'/cloud-cluster='"$PRIMARY_LKC"'"},
          {"name": "secondary", "member_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$SECONDARY_ENV"'/cloud-cluster='"$SECONDARY_LKC"'"}],
        "active_member": "primary"}}'
```

Done when `GET /switchover/v1/switchover-pairs/{sw}?environment=<pair-env-id>` shows `status.phase: READY_TO_FAILOVER`. `FAILED` means validation failed, and the pair must be deleted and recreated [3]. Read `status.conditions` for the reason [1].

### 7.6 Phase 5: endpoint pair and global URL

Only where the public lookup is allowed (section 4.1). Read each network's CRN from the network resource, then create the endpoint pair with `type: private` on both sides.

```bash
curl -sS -X POST "https://api.confluent.cloud/switchover/v1/switchover-endpoints" \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{"spec": {"display_name": "dr-pair-endpoint",
        "parent_resource_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'/switchover-pair='"$SW"'",
        "endpoints": [
          {"name": "primary-ep",   "endpoint_filter": {"type": "private", "network_crn": "'"$PRIMARY_NETWORK_CRN"'"}},
          {"name": "secondary-ep", "endpoint_filter": {"type": "private", "network_crn": "'"$SECONDARY_NETWORK_CRN"'"}}]}}'
```

Enterprise clusters use `access_point_crn` in place of `network_crn` [1]. Build the global URL as `glkc-<sw-id>-<se-id>.global.glb.confluent.cloud:9092` [1]. Done when `status.phase` is `READY` and the global URL resolves from every client network to the active cluster's endpoint IPs (section 6).

### 7.7 Phase 6: schemas and client access

Automatic Failover doesn't manage Schema Registry [1]. Schema Linking runs as its own link. In steady state, the primary registry is `READWRITE` and the secondary is `IMPORT`, so only Schema Linking writes to the secondary [12]. The Schema Linking docs describe the reversal in this order, starting once registry A is back up [12]. In steady state registry B accepts new schemas only through Schema Linking [12], so producers that register new schemas can't do so on B until step 5. If that can't wait, our recommendation is that the incident commander sets registry B to `READWRITE` at failover, and the steps below then bring registry A level when it returns. Terraform can't reach registry A during the outage.

**Failover (cluster B becomes the active registry)**

1. Owner: schema platform. Pause the exporter that copies A to B: `confluent schema-registry exporter pause <name>`, or `PUT /exporters/{name}/pause`.
2. Owner: schema platform. Set registry A to `IMPORT` with the Terraform resource `confluent_schema_registry_cluster_mode`. Use the Terraform resource, not a manual change, so the mode stays in state.
3. Owner: schema platform. Create an exporter from registry B to registry A. Use the exporter configuration from the Schema Linking documentation (section 12) [12], with a service-account key for registry A.
4. Owner: schema platform. Wait until the B-to-A exporter reports `RUNNING` and every schema registered during the outage appears on A. Check with `confluent schema-registry exporter status describe <name>`.
5. Owner: schema platform, with the incident commander. Set registry B to `READWRITE`.

**Failback (cluster A becomes the active registry again)**

1. Owner: schema platform. Pause the B-to-A exporter.
2. Owner: schema platform. Set registry A to `READWRITE`.
3. Owner: schema platform. Set registry B to `IMPORT`.
4. Owner: schema platform. Resume the A-to-B exporter, and check that it reports `RUNNING`.

Non-interactive runs: exporter pause, create and resume are available through the Schema Registry REST API [12]. Mode changes run through Terraform [12]. The CLI needs `confluent login` for interactive use. Confluent doesn't document whether a CLI API key login exists, so the CI path uses REST and Terraform only. Every app depends on this sequence, so it is rehearsed in the pilot with the owner named above.

Create every client role binding on both clusters, and move the pilot's clients to Global API keys, OAuth or mTLS with the configuration in sections 4.2 and 4.3. Done when a test client authenticates and reads from both clusters with the same credentials.

### 7.8 Phase 6: pilot in non-production

Run in non-production with the endpoint pair and clients on the global URL. Run a planned failover and failback, then an unplanned failover, recovery, restore and failback (section 5). Record client resume time for each. Also measure the drain time for the planned call, and test how long the pair can wait in `READY_TO_RESTORE` without a RESTORE call. Measure the RPO and RTO from the outage, and the duplicate rate per producer (section 4.2). For each stateful app, time the state rebuild and check its results against a known-good run (section 4.4). The results set the thresholds in sections 5.2 and 5.4.

The pilot also settles what the documentation leaves open. Record each result in the DR plan:

- How long the pair can stay in `READY_TO_RESTORE`, and which mirror status a topic shows before RESTORE (section 5.4).
- Whether a holding topic such as `dr.recovery.<topic>` survives RESTORE (section 5.4).
- Whether the global URL resolves from each client network before and after a planned failover, and whether a forwarder is needed (section 6.2).
- Whether a link next to the pair, between two clusters outside it, leaves the pair in `READY_TO_FAILOVER` (section 3.4).
- How long the Support allow-list request takes on the non-production pair (section 5.4).

Done when both failover types complete, consumers show no gaps after the planned failover, the pair returns to `READY_TO_FAILOVER` with the primary active, and the measured RTO and RPO are written into the DR plan as pilot measurements, not production commitments.

### 7.9 Phase 7: production cutover gates

Production clients move only after these gates pass, in this order:

1. The non-production pilot (section 7.8) passed for both failover types.
2. The production pair is `READY_TO_FAILOVER`, with no clients connected to cluster B.
3. The section 6 checks pass from every production client network against both regions.
4. The production schema exporters are running, and client role bindings exist on both production clusters.
5. Confluent Support has confirmed in writing the request path, severity and turnaround for the recovery allow-list (section 5.4). The documented link delete (section 7.4, step 5) has run in non-production without a stuck link.

After the gates, move one app at a time. Change its `bootstrap.servers` and credentials to the global URL and its Global key, OAuth identity or client certificate. Rollback is to revert the app to its cluster bootstrap and old credentials, and keep the old credentials until the app proves the new ones.

## 8. Failure modes

### 8.1 A client network can't reach one region

The pair and global URL fail over correctly, and clients in that network time out or fail to resolve the cluster B hostname. Nothing in the pair's status shows it. The only defense is the section 6 readiness check, run from every client network against both regions before the pair is used and after any network change.

### 8.2 The public lookup for the global URL is blocked

Clients can't bootstrap at all, even before failover, because the global URL must resolve over public DNS [1]. Typical causes are an internal zone overriding `confluent.cloud`, a DNS firewall rejecting a public answer that points to a private name, or an on-premises forwarder that can't follow the CNAME into the private zone. Fix it with the resolver change the `dig` test in section 6 identifies, not a forwarder chosen in advance. If the public lookup isn't allowed at all, use manual Cluster Linking DR (section 9).

### 8.3 The pair goes to FAILED, or a deleted link won't go away

The usual causes are an extra cluster link on a member (section 3.4), link IDs that differ between the two sides (section 7.4), or clients on cluster B at pairing [1]. Read `status.conditions`, delete the pair, fix the cause and recreate it [1][3].

The documented delete path is the one in section 7.4, step 5. In a pilot, a link deleted on both sides still appeared with a blank name and couldn't be removed through the API. Confluent doesn't document that state. Treat it as a support case, not a normal delete. In production, open a Support case with the account team, at high severity, naming the pair ID, the link name, both cluster IDs and the time of the first error. A non-production rebuild doesn't clear a production link, so it isn't a recovery path. Confluent documents neither the Support path nor its turnaround (gate 5 in section 7.9).

> **Recommendation for the platform team:** Sections 8.1 and 8.2 are network conditions the pair can't detect. The blank-name link was observed in a pilot, not documented. To test: before go-live, rerun the section 6 checks from every client network after the last network change, and confirm `dig` on the global URL from each one. Get the Support path in writing before the section 7.9 gates. Owner: the platform team, with the network team for the checks. Revisit when Confluent documents the path and turnaround for a link that can't be deleted.

## 9. Alternative considered: manual Cluster Linking DR

Manual Cluster Linking DR is Confluent's documented active-passive switchover [2][5]. It uses Cluster Linking without a pair: promote the mirror topics on the passive cluster, reverse the link, and move clients by DNS, load balancer or configuration change [2]. Its lag recovery is documented end to end, and it finds the failover offsets in the mirror output and points consumers at the original cluster [5].

| Criterion | Automatic Failover (proposed) | Manual Cluster Linking DR |
|---|---|---|
| **Data-side failover** | One call | A scripted sequence of calls |
| **Client cutover** | Automatic through the global URL | Configuration change or customer-owned DNS |
| **Public DNS lookup** | Required for the global URL | None |
| **Reading unmirrored records off cluster A** | Needs a Support allow-list | Direct, using the failover offsets, while the link exists [5] |
| **AWS `us-west-2` in production** | Not allowed during Limited Availability [1] | No region restriction stated in the manual DR tutorial |
| **Client version** | Kafka 4.0 or later | No minimum stated in the manual DR tutorial |
| **Product status** | Limited Availability, billed from 2026-12-01 [1] | Standard Cluster Linking workflow [2][5] |
| **Published RTO or SLA** | None | None |

Manual DR is the right answer today where region policy excludes Automatic Failover, where public DNS lookups are prohibited, or where every record must be recoverable without a vendor dependency. Build it to Automatic Failover's rules in section 1.1: bidirectional, `OUTBOUND`, all topics, offset and ACL sync, Global keys, OAuth or mTLS, and Kafka 4.0 clients. Moving to Automatic Failover then adds a pair and an endpoint on top of the existing link. Confluent supports that because the pair is created on an existing cluster link that meets the prerequisites [1].

> **Recommendation for the platform team:** Build the manual DR link to every Automatic Failover prerequisite from day one, including Global keys, OAuth or mTLS for clients, so adding the pair later is a supported step rather than a rebuild. To test: in non-production, create a pair on a manual DR link built this way. It reaches `READY_TO_FAILOVER` without recreating the link.

## 10. Points to plan for

| Topic | Detail |
|---|---|
| **Terraform** | Terraform provider 2.96.0 has `confluent_switchover_pair` and `confluent_switchover_endpoint` resources, both labeled Preview and not covered by Confluent SLAs [16]. `confluent_cluster_link` is General Availability and supports bidirectional links [16]. Terraform can't trigger failover, restore or failback [1][16]. The pair's `active_member` is owned by the service, so Terraform reads it back and doesn't drive it. Source of record: Terraform for the pair, endpoint and links, with the pair's Preview status recorded in the DR standard. The failover state is the API's, read through the pair. Terraform-managed links hold their Kafka API keys in state, so state needs the same protection as the keys. |
| **Schema Registry** | Not managed by Automatic Failover. Schema Linking runs as its own link. The reversal sequence is in section 7.7 [12]. |
| **Fully managed connectors** | Offsets aren't replicated by the link. The tutorial documents retrieving them through the connector offsets API [1]. Applying them on the other side is the platform team's step. |
| **Kafka Streams, ksqlDB and Flink** | The app team's state plan in section 4.4, with the measured rebuild time in the app's RTO. |
| **Credentials** | Global API keys, OAuth or mTLS for clients. Set `prevent_destroy` on the cluster link resource. Rotate the link's Global key by the provider's procedure: create a new key, update the link's credentials, apply, then remove the old key [16]. |
| **mTLS clients** | Supported, confirmed directly by Confluent, not yet in the tutorial. The identity pool needs role bindings on both clusters (section 4.3). Inventory mTLS clients early and keep the confirmation on file. |
| **DNS caching** | Client and resolver caching add to client failover time. Set short JVM DNS caching and check sidecar caches. |
| **Billing** | Billing starts December 1, 2026 [1]. The docs give no price or formula. Get the rate and the mirror storage cost from the account team. Size cluster B with the same CKUs as cluster A [1]. |

## 11. Next steps

1. The platform team builds phases 0 to 5 in non-production, including the endpoint pair, and runs the pilot (phase 6) before any production client moves.
2. The network team runs the section 6 checks from every client network against both regions and closes the gaps.
3. The platform team gets written confirmation from Confluent of the production status, the recovery allow-list path and the Support path for a stuck link, before the section 7.9 gates. File the mTLS support confirmation with them (section 4.3).
4. App teams inventory client versions, credential types, stateful components against section 1.2, and each record type's idempotency against the test in section 5.4.
5. The incident owner adds sections 5.2 to 5.4 to the incident runbook, with thresholds set from the pilot, and names who may trigger failover, who opens the Support case and who signs off RESTORE.

## 12. Sources

Statements in this document come from the Confluent and Apache Kafka documentation below. Confluent text was checked on 2026-12-03 against the Automatic Failover tutorial [1], the switchover and cluster link API definitions [3][15], the cluster link and mirror topic pages [7][8], the PrivateLink DNS page [6], the private networking page [4], the manual DR tutorial [5], the Schema Linking documentation [12], the OAuth client pages [13][14] and the Terraform provider documentation [16]. mTLS support for Automatic Failover comes from a direct confirmation by Confluent in December 2026, not from the documentation. On 2026-12-08 the tutorial still listed only OAuth and Global API keys [1]. Support status should be rechecked before each environment promotion. Where the documentation doesn't state something, a recommendation callout says so, or the pilot tests it (section 7.8).

| Ref | Confluent document | URL |
|---|---|---|
| **[1]** | Cluster Linking Automatic Failover Tutorial for Active-Passive Deployments | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/dr-automatic-failover-tutorial.html |
| **[2]** | Disaster Recovery and Failover on Confluent Cloud | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/dr-failover.html |
| **[3]** | Confluent Cloud API reference: Switchover Pairs and Switchover Endpoints (switchover/v1) | docs.confluent.io/cloud/current/switchover-pairs-switchover-v-1.html and switchover-endpoints-switchover-v-1.html |
| **[4]** | Manage Private Networking for Cluster Linking on Confluent Cloud | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/private-networking.html |
| **[5]** | Cluster Linking Active-Passive Manual Switchover Tutorial | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/dr-manual-switch-active-passive.html |
| **[6]** | Use AWS PrivateLink with Confluent Cloud (DNS resolution options, cross-region note) | docs.confluent.io/cloud/current/networking/private-links/aws-privatelink.html |
| **[7]** | Configure and Manage Cluster Links on Confluent Cloud | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/cluster-links-cc.html |
| **[8]** | Manage Mirror Topics for Cluster Linking on Confluent Cloud (including `cluster.link.prefix`) | docs.confluent.io/cloud/current/multi-cloud/cluster-linking/mirror-topics-cc.html |
| **[9]** | Configure mutual TLS (mTLS) authentication on Confluent Cloud | docs.confluent.io/cloud/current/security/authenticate/workload-identities/identity-providers/mtls/configure.html |
| **[10]** | Manage Certificate Identity Pools for mTLS authentication on Confluent Cloud | docs.confluent.io/cloud/current/security/authenticate/workload-identities/identity-providers/mtls/identity-pool.html |
| **[11]** | Apache Kafka documentation: System Properties (`org.apache.kafka.sasl.oauthbearer.allowed.urls`, since 4.0.0) | kafka.apache.org/documentation/#system_properties |
| **[12]** | Schema Linking on Confluent Cloud (exporters, IMPORT mode, Schema Registry failover strategy) | docs.confluent.io/cloud/current/sr/schema-linking.html |
| **[13]** | Configure Java Clients for OAuth/OIDC on Confluent Cloud (client 4.1.0 properties, 4.0.x JAAS, `allowed.urls`) | docs.confluent.io/cloud/current/security/authenticate/workload-identities/identity-providers/oauth/clients/java-clients.html |
| **[14]** | Configure Kafka Clients for OAuth 2.0 Authentication in Confluent Cloud (supported clients and minimum versions) | docs.confluent.io/cloud/current/security/authenticate/workload-identities/identity-providers/oauth/clients/overview.html |
| **[15]** | Confluent Cloud OpenAPI specification (switchover/v1 schemas, Kafka REST cluster links and mirror topics, consumer groups) | docs.confluent.io/cloud/current/openapi.yaml |
| **[16]** | Terraform provider `confluentinc/confluent` 2.96.0: `confluent_switchover_pair`, `confluent_switchover_endpoint`, `confluent_cluster_link` resource docs | registry.terraform.io/providers/confluentinc/confluent/latest/docs/resources/switchover_pair (and switchover_endpoint, cluster_link) |
