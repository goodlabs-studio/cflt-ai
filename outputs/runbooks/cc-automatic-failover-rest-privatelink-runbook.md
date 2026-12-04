# Confluent Cloud one-click DR over REST: two existing PrivateLink clusters

GoodLabs Studio · v0.2 · 2026-11-23 · Draft for review

## 1. Purpose and summary

This runbook sets up Confluent Cloud Automatic Failover (one-click DR) using only REST calls authenticated with API keys. It uses no Confluent CLI, no Terraform and no `confluent login`. It starts from two Dedicated clusters that already exist in different regions, both on PrivateLink networks, in the same organization.

We recommend this path when the operator can't use the CLI (for example, SSO login doesn't work from a headless host). Every step the CLI does has a documented REST equivalent. The payloads below come from the REST tab of the Confluent Automatic Failover tutorial and the `switchover/v1` OpenAPI spec, checked 2026-11-18.

The calls go to two different places, and that decides where you run them:

| Calls | Endpoint | Credential | Network path |
|---|---|---|---|
| Identity, role bindings, API keys, cluster and network reads, switchover pair, endpoint, failover | `https://api.confluent.cloud` | Cloud API key | Internet egress |
| Cluster link create and verify, topic and mirror checks | Each cluster's private REST endpoint, `https://lkc-....private.confluent.cloud:443` | Global API key of the link service account | PrivateLink to **both** clusters |

Run everything from one admin host that has internet egress and a working PrivateLink path, with private DNS, to both clusters. Confluent states that link commands "require that the location where you are running them has access to the destination cluster". A host that can only reach one region can't create the second side of the link.

The Console only shows the link if the browser can reach the clusters privately: "if your browser cannot access the destination cluster, you will not see any cluster links on that cluster". The pair and the endpoint have no Console view. Check them with the GET calls in 4.5 and 4.6.

The switchover endpoint (global bootstrap) is optional. Without it, the pair still gives one-call failover of the data plane, and clients change `bootstrap.servers` themselves. With it, clients follow the active cluster through `glkc-<sw>-<se>.global.glb.confluent.cloud:9092`, which must resolve over public DNS. Section 4.6 covers both.

## 2. How it works

### 2.1 What is deployed

| Object | What it does |
|---|---|
| Bidirectional cluster link `dr-link` | Same name and link ID on both clusters. Mirrors every topic, consumer offsets and ACLs from the active side to the passive side. |
| Switchover pair `sw-...` | Sits on top of the link. Records which member is active, checks the setup, and runs `PLANNED`, `UNPLANNED` and `RESTORE` failovers as one call each. |
| Switchover endpoint `se-...` (optional) | Picks which network endpoint on each cluster the global bootstrap resolves to, and follows the pair's active member. |

### 2.2 Pair phases

| Phase | Meaning |
|---|---|
| `PROVISIONING` | Being created and validated |
| `READY_TO_FAILOVER` | Validated. A planned or unplanned failover can run |
| `UPDATING` | A failover, failback or restore is running |
| `READY_TO_RESTORE` | An unplanned failover finished. Run `RESTORE` before failing back |
| `FAILED` | Validation failed. Read `status.conditions`, then delete and recreate the pair |
| `DEPROVISIONING` | Being deleted |

## 3. Readiness checks

Every item must be true before you create the pair. The pair goes to `FAILED` otherwise.

| Check | Requirement |
|---|---|
| Cluster type | Dedicated or Enterprise on both sides, same organization. Environments may differ |
| Region | For production, neither cluster is in AWS `us-west-2`. Confluent lists that region as a production disqualifier during Limited Availability |
| Scale | Fewer than 1,000 active consumer groups |
| Private linking | Private Dedicated to private Dedicated Cluster Linking is supported within one organization, in the regions the Cluster Linking private networking page lists. Check both regions against that list |
| Existing links | Neither cluster is the destination of another link, has another bidirectional link, or is the source of a source-initiated (`INBOUND`) link. A link from any third cluster into the primary blocks the pair |
| Secondary state | No producers, no consumers and no active consumer groups on the secondary |
| BYOK | If used, configured on both clusters before pairing |
| Billing | Automatic Failover is free until 2026-12-01 and billed after that |

## 4. Setup runbook

### 4.1 Bootstrap credential and variables

You need one Cloud API key before any REST call works. Create it in the Console, which works with SSO in a browser:

1. In Accounts & access, create a service account `dr-admin-sa`.
2. Grant it `OrganizationAdmin`, or `EnvironmentAdmin` on both cluster environments and on the environment that will host the pair.
3. Create an API key owned by `dr-admin-sa` with **Cloud resource management** scope. Store the secret in a vault, not in shell history.

Set the variables on the admin host. Use `read -s` for secrets.

```bash
# Cloud API key of dr-admin-sa (control plane: api.confluent.cloud)
export CLOUD_API_KEY=<cloud-api-key>
read -s CLOUD_API_SECRET; export CLOUD_API_SECRET

export ORG=<org-id>                 # Console: Organization settings
export PRIMARY_ENV=<env-id>
export SECONDARY_ENV=<env-id>
export PAIR_ENV=$PRIMARY_ENV        # environment that hosts the pair
export PRIMARY_LKC=<lkc-id>
export SECONDARY_LKC=<lkc-id>
```

Smoke test. A 401 means the key is wrong; a 403 means the role binding is missing.

```bash
curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/org/v2/environments" | jq -r '.data[].id'
```

### 4.2 Read cluster endpoints and network CRNs

The `endpoints` map on each cluster holds the PrivateLink bootstrap and REST endpoint. The older `kafka_bootstrap_endpoint` and `http_endpoint` fields are deprecated.

```bash
curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/cmk/v2/clusters/$PRIMARY_LKC?environment=$PRIMARY_ENV" \
  | jq '{network: .spec.network.id, endpoints: .spec.endpoints}'

curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/cmk/v2/clusters/$SECONDARY_LKC?environment=$SECONDARY_ENV" \
  | jq '{network: .spec.network.id, endpoints: .spec.endpoints}'
```

Pick the entry whose `connection_type` is the PrivateLink one and set:

```bash
export PRIMARY_BOOTSTRAP=<lkc-...private.confluent.cloud:9092>
export SECONDARY_BOOTSTRAP=<lkc-...private.confluent.cloud:9092>
export PRIMARY_REST=<lkc-...private.confluent.cloud:443>      # host:port, no https://
export SECONDARY_REST=<lkc-...private.confluent.cloud:443>
export PRIMARY_NETWORK=<n-id>
export SECONDARY_NETWORK=<n-id>
```

Read the full network CRNs, needed only for the endpoint pair in 4.6:

```bash
export PRIMARY_NETWORK_CRN=$(curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/networking/v1/networks/$PRIMARY_NETWORK?environment=$PRIMARY_ENV" \
  | jq -r '.metadata.resource_name')
export SECONDARY_NETWORK_CRN=$(curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/networking/v1/networks/$SECONDARY_NETWORK?environment=$SECONDARY_ENV" \
  | jq -r '.metadata.resource_name')
echo "$PRIMARY_NETWORK_CRN"; echo "$SECONDARY_NETWORK_CRN"
```

Check the admin host can reach both private REST endpoints before going further:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "https://$PRIMARY_REST/kafka/v3/clusters/$PRIMARY_LKC"
curl -sS -o /dev/null -w '%{http_code}\n' "https://$SECONDARY_REST/kafka/v3/clusters/$SECONDARY_LKC"
```

A `401` from both means routing, DNS and TLS work and only credentials are missing, which is the expected result at this point. A timeout or DNS error means the host has no PrivateLink path to that cluster.

### 4.3 Identity for the link

The link runs as its own service account with a Global API key, so one credential works on both clusters.

```bash
# Service account used only by the DR link
curl -sS "https://api.confluent.cloud/iam/v2/service-accounts" -X POST \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{"display_name": "dr-link-sa", "description": "Cluster link identity for DR pair"}' | jq .
export CL_SA=<sa-id>

# CloudClusterAdmin on both clusters: the link manages topics on both sides during failover
for pair in "$PRIMARY_ENV:$PRIMARY_LKC" "$SECONDARY_ENV:$SECONDARY_LKC"; do
  env=${pair%%:*}; lkc=${pair##*:}
  curl -sS "https://api.confluent.cloud/iam/v2/role-bindings" -X POST \
    -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
    -d '{
      "principal": "User:'"$CL_SA"'",
      "role_name": "CloudClusterAdmin",
      "crn_pattern": "crn://confluent.cloud/organization='"$ORG"'/environment='"$env"'/cloud-cluster='"$lkc"'"
    }' | jq .
done

# Global API key owned by dr-link-sa; cluster-scoped keys can't follow a failover
curl -sS "https://api.confluent.cloud/iam/v2/api-keys" -X POST \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{
    "spec": {
      "display_name": "dr-link global key",
      "description": "dr-link global key",
      "owner": {"id": "'"$CL_SA"'"},
      "resource": {"id": "global"}
    }
  }' | jq .
export CL_API_KEY=<key-id>
read -s CL_API_KEY_SECRET; export CL_API_KEY_SECRET
```

The secret is shown once, in the create response. New role bindings take a few seconds to apply. If the next step returns an authorization error, wait and retry.

Confirm no other links exist on either cluster. Both lists must be empty:

```bash
curl -sS -u "$CL_API_KEY:$CL_API_KEY_SECRET" "https://$PRIMARY_REST/kafka/v3/clusters/$PRIMARY_LKC/links" | jq '.data'
curl -sS -u "$CL_API_KEY:$CL_API_KEY_SECRET" "https://$SECONDARY_REST/kafka/v3/clusters/$SECONDARY_LKC/links" | jq '.data'
```

### 4.4 Bidirectional cluster link

One config file serves both directions.

```bash
cat > dr-link.config <<EOF
# Both sides are peers; required by Automatic Failover
link.mode=BIDIRECTIONAL
# Mirror every current and future topic; Automatic Failover requires all topics
auto.create.mirror.topics.enable=true
auto.create.mirror.topics.filters={"topicFilters": [{"name": "*","patternType": "LITERAL","filterType": "INCLUDE"}]}
topic.config.sync.ms=1000
# Carry committed offsets so consumers resume near where they stopped
consumer.offset.sync.enable=true
consumer.offset.group.filters={"groupFilters": [{"name": "*","patternType": "LITERAL","filterType": "INCLUDE","topicTypes": ["LOCAL_MIRROR"]}]}
consumer.offset.sync.ms=1000
# Carry ACLs; RBAC role bindings are not synced (see 4.7)
acl.sync.enable=true
acl.filters={ "aclFilters": [ { "resourceFilter": { "resourceType": "any", "patternType": "any" }, "accessFilter": { "operation": "any", "permissionType": "any" } } ] }
acl.sync.ms=1000
# Remote side: Global key of dr-link-sa
security.protocol=SASL_SSL
sasl.mechanism=PLAIN
sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username="$CL_API_KEY" password="$CL_API_KEY_SECRET";
# Local side: the same key, so one file works in both directions
local.security.protocol=SASL_SSL
local.sasl.mechanism=PLAIN
local.sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username="$CL_API_KEY" password="$CL_API_KEY_SECRET";
EOF

# Convert to the REST "configs" array
CONFIGS_JSON=$(jq -c -Rn '
  [inputs
    | select(length > 0 and (startswith("#") | not))
    | capture("^(?<name>[^=]+)=(?<value>.*)$")]
' dr-link.config)
rm dr-link.config
```

Create the primary side first. Create the secondary side only after the first call succeeds. Creating both at once can give two different link IDs, and the pair then fails with `REMOTE_LINK_NOT_FOUND`.

```bash
# 1. Primary side
curl -sS "https://$PRIMARY_REST/kafka/v3/clusters/$PRIMARY_LKC/links?link_name=dr-link" -X POST \
  -u "$CL_API_KEY:$CL_API_KEY_SECRET" -H "Content-Type: application/json" \
  -d '{
    "remote_cluster_id": "'"$SECONDARY_LKC"'",
    "configs": '"${CONFIGS_JSON%]}"',{"name": "bootstrap.servers", "value": "'"$SECONDARY_BOOTSTRAP"'"}]
  }' | jq .

# 2. Secondary side, only after step 1 returns success
curl -sS "https://$SECONDARY_REST/kafka/v3/clusters/$SECONDARY_LKC/links?link_name=dr-link" -X POST \
  -u "$CL_API_KEY:$CL_API_KEY_SECRET" -H "Content-Type: application/json" \
  -d '{
    "remote_cluster_id": "'"$PRIMARY_LKC"'",
    "configs": '"${CONFIGS_JSON%]}"',{"name": "bootstrap.servers", "value": "'"$PRIMARY_BOOTSTRAP"'"}]
  }' | jq .
```

> **Recommendation for the platform team:** set `bootstrap.servers` in each link to the remote cluster's PrivateLink bootstrap from 4.2. The tutorial's worked example uses public clusters, so the bootstrap choice for a private-to-private link is our inference from the supported-combinations table. To test: the link `link_state` reads `ACTIVE` on both sides within a few minutes of step 2. If it stays unavailable, open a Support case before going further.

Verify. Both sides must be `ACTIVE` with the same `link_id`:

```bash
for side in "$PRIMARY_REST:$PRIMARY_LKC" "$SECONDARY_REST:$SECONDARY_LKC"; do
  rest=${side%:*}; lkc=${side##*:}
  curl -sS -u "$CL_API_KEY:$CL_API_KEY_SECRET" \
    "https://$rest/kafka/v3/clusters/$lkc/links/dr-link" | jq '{link_id, link_state, link_error}'
done
```

If the IDs differ, delete the link on both clusters and create it again, one side at a time.

### 4.5 Switchover pair

```bash
export PRIMARY_CLUSTER_CRN="crn://confluent.cloud/organization=$ORG/environment=$PRIMARY_ENV/cloud-cluster=$PRIMARY_LKC"
export SECONDARY_CLUSTER_CRN="crn://confluent.cloud/organization=$ORG/environment=$SECONDARY_ENV/cloud-cluster=$SECONDARY_LKC"

curl -sS "https://api.confluent.cloud/switchover/v1/switchover-pairs" -X POST \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{
    "spec": {
      "display_name": "dr-pair",
      "environment_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'",
      "members": [
        {"name": "primary", "member_crn": "'"$PRIMARY_CLUSTER_CRN"'"},
        {"name": "secondary", "member_crn": "'"$SECONDARY_CLUSTER_CRN"'"}
      ],
      "active_member": "primary"
    }
  }' | jq .
export SW=<sw-id>
```

Poll until `READY_TO_FAILOVER`. If it shows `FAILED`, the reason is in `conditions`:

```bash
curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/switchover/v1/switchover-pairs/$SW?environment=$PAIR_ENV" \
  | jq '{phase: .status.phase, active: .spec.active_member, conditions: .status.conditions}'
```

The pair and failover API doesn't accept OAuth during Limited Availability. Use the Cloud API key.

### 4.6 Client routing: endpoint pair or client cutover

Choose one before onboarding clients.

| | Endpoint pair (global bootstrap) | No endpoint pair |
|---|---|---|
| Client cutover on failover | Automatic, through `rebootstrap` | App teams change `bootstrap.servers` and restart |
| Public DNS lookup | Required for `*.global.glb.confluent.cloud` | None |
| Client version | Kafka 4.0+ | Any supported version |
| Network work | Both PrivateLink paths and both private zones from every client network | Same |

We recommend the endpoint pair when the security team approves one conditional forwarder for `global.glb.confluent.cloud`. It's the only option that moves clients without a deployment. Without that approval, skip this section and give app teams both bootstraps in config so cutover is a switch, not an edit.

> **Recommendation for the platform team:** running the pair without an endpoint is our reading of the API. The pair reaches `READY_TO_FAILOVER` and fails over on its own, but the docs always show the two together. To test: run the planned failover in 4.8 with no endpoint created and confirm the pair returns to `READY_TO_FAILOVER` with `secondary` active.

To create the private endpoint pair:

```bash
curl -sS "https://api.confluent.cloud/switchover/v1/switchover-endpoints" -X POST \
  -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" \
  -d '{
    "spec": {
      "display_name": "dr-pair-endpoint",
      "parent_resource_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'/switchover-pair='"$SW"'",
      "endpoints": [
        {"name": "primary-ep",   "endpoint_filter": {"type": "private", "network_crn": "'"$PRIMARY_NETWORK_CRN"'"}},
        {"name": "secondary-ep", "endpoint_filter": {"type": "private", "network_crn": "'"$SECONDARY_NETWORK_CRN"'"}}
      ]
    }
  }' | jq .
export SE=<se-id>

# Wait for READY; the response also shows each side's resolved private hostname
curl -sS -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/switchover/v1/switchover-endpoints/$SE?environment=$PAIR_ENV" | jq .

# No API returns the global bootstrap; it's built from the two IDs
export GLOBAL_BOOTSTRAP="glkc-$SW-$SE.global.glb.confluent.cloud:9092"
```

For Enterprise clusters with PrivateLink access points, use `"access_point_crn"` in place of `"network_crn"`. Each side sets exactly one of the two.

Network work that must be in place for the global bootstrap:

1. Every client network routes to the PrivateLink endpoints of **both** clusters, through a second endpoint, Transit Gateway, peering or Direct Connect.
2. Both clusters' `.private.confluent.cloud` private zones resolve from every client network, including on-premises resolvers.
3. Client resolvers resolve `*.global.glb.confluent.cloud` over public DNS. On-premises resolvers need a conditional forwarder for that zone.
4. Proxies and firewalls pass TLS SNI unchanged. Rewriting SNI breaks failover.
5. Security groups or NSGs on both endpoint sets allow 443 and 9092 from every client CIDR.

How a client reaches the active private cluster through the global bootstrap:

1. The client looks up `glkc-<sw>-<se>.global.glb.confluent.cloud` through public DNS.
2. Confluent's answer points to the active member's private hostname, the one shown for that side in the endpoint GET above.
3. The client's private DNS zone for that cluster resolves the hostname to the local PrivateLink endpoint IP.
4. The client opens TLS with the hostname in SNI, and the connection lands on the active cluster.
5. After a failover, step 2 points to the other cluster. Clients with `metadata.recovery.strategy=rebootstrap` look up the global name again and land there.

> **Recommendation for the platform team:** Confluent documents steps 1, 4 and 5. The record type in step 2 (a CNAME to the private hostname) is our inference from the documented public DNS requirement and the endpoint's resolved hostnames. It's why both private zones must resolve from every client network. To test: from a client network, look up the global name before and after the planned failover in 4.8, and confirm the answer follows the active cluster to its PrivateLink IP.

Never put the global bootstrap in the cluster link config. The docs say that makes every topic fail.

### 4.7 Client access on both clusters

RBAC role bindings don't sync across the link, so create every client role binding on both clusters with the same `iam/v2/role-bindings` call as 4.3. ACLs sync through the link. Clients authenticate with Global API keys or OAuth. Cluster-scoped API keys can't follow a failover.

Client settings for the endpoint-pair option:

```properties
# The only bootstrap a client uses; never a member cluster's own bootstrap
bootstrap.servers=glkc-<sw>-<se>.global.glb.confluent.cloud:9092
# Go back to the global bootstrap when cached metadata goes stale after failover
metadata.recovery.strategy=rebootstrap
# Producers otherwise wait 5 minutes before re-bootstrapping after an unplanned failover
metadata.recovery.rebootstrap.trigger.ms=30000
```

Kafka REST clients aren't supported through the global bootstrap.

### 4.8 Acceptance test

The test needs a Kafka 4.0+ producer and consumer for the client side. REST can't stand in for that part.

```bash
# Test topic on the primary
curl -sS "https://$PRIMARY_REST/kafka/v3/clusters/$PRIMARY_LKC/topics" -X POST \
  -u "$CL_API_KEY:$CL_API_KEY_SECRET" -H "Content-Type: application/json" \
  -d '{"topic_name": "dr-test", "partitions_count": 3}' | jq .

# Mirror on the secondary, with lag
curl -sS -u "$CL_API_KEY:$CL_API_KEY_SECRET" \
  "https://$SECONDARY_REST/kafka/v3/clusters/$SECONDARY_LKC/links/dr-link/mirrors/dr-test" | jq .
```

Then run a producer and a consumer against the global bootstrap (or the primary bootstrap without an endpoint pair), and run the planned failover and failback from section 5. Pass conditions: the pair returns to `READY_TO_FAILOVER` after each step, consumers see no gaps, and clients resume within the time you record as the measured RTO.

## 5. Operating the pair

All calls use the Cloud API key and the same URL. Only the body changes.

```bash
failover() {   # usage: failover <PLANNED|UNPLANNED|RESTORE> [primary|secondary]
  local type=$1 member=$2 body
  body='{"spec": {"environment_crn": "crn://confluent.cloud/organization='"$ORG"'/environment='"$PAIR_ENV"'", "failover_type": "'"$type"'"'
  [ -n "$member" ] && body+=', "active_member": "'"$member"'"'
  body+='}}'
  curl -sS "https://api.confluent.cloud/switchover/v1/switchover-pairs/${SW}:failover" -X POST \
    -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" -H "Content-Type: application/json" -d "$body" | jq .
}
```

| Situation | Call | Result |
|---|---|---|
| Planned move to DR (primary healthy) | `failover PLANNED secondary` | Waits for lag and offsets to reach zero. No data loss. Fail back directly |
| Primary down | `failover UNPLANNED secondary` | Promotes the secondary at once. Unmirrored data isn't on it. Pair ends in `READY_TO_RESTORE` |
| Primary recovered after unplanned | `failover RESTORE` | Truncates unmirrored data on the old primary and catches it up. Permanent |
| Fail back | `failover PLANNED primary` | Original primary active again, secondary topics revert to mirrors |

Poll the pair after every call (4.5) and wait for `READY_TO_FAILOVER` before the next one. Failover takes about 50 seconds plus about one second per topic. That's Confluent's order-of-magnitude estimate, not an SLA. You can start with `PLANNED` and escalate to `UNPLANNED` if it takes too long, which accepts the data loss and the restore step.

Before `RESTORE`, recover any records that exist only on the old primary. Consumers can't read the passive cluster until Confluent Support allow-lists them. Restore must also not truncate into tiered storage, or the topic enters `PENDING_RESTORE_MIRROR` and must be deleted and recreated.

Read access to the pair needs `EnvironmentOperator` or higher on the pair's environment. `CloudClusterAdmin` alone returns 403.

## 6. Rollback

Removing the DR build leaves both clusters and their data in place. Delete in this order:

```bash
# 1. Endpoint pair (if created)
curl -sS -X DELETE -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/switchover/v1/switchover-endpoints/$SE?environment=$PAIR_ENV"
# 2. Pair (retry after a moment if it says the endpoint must be deleted first)
curl -sS -X DELETE -u "$CLOUD_API_KEY:$CLOUD_API_SECRET" \
  "https://api.confluent.cloud/switchover/v1/switchover-pairs/$SW?environment=$PAIR_ENV"
# 3. Link on both clusters
curl -sS -X DELETE -u "$CL_API_KEY:$CL_API_KEY_SECRET" "https://$SECONDARY_REST/kafka/v3/clusters/$SECONDARY_LKC/links/dr-link"
curl -sS -X DELETE -u "$CL_API_KEY:$CL_API_KEY_SECRET" "https://$PRIMARY_REST/kafka/v3/clusters/$PRIMARY_LKC/links/dr-link"
```

Mirror topics on the passive cluster stay read-only until promoted or deleted. Delete the Global and Cloud API keys when the build is retired.

## 7. Open questions and next steps

### 7.1 Open questions

| Question | Owner | Why it matters |
|---|---|---|
| Will security approve a conditional forwarder for `global.glb.confluent.cloud`? | Security team | Decides between the endpoint pair and client-side cutover |
| Do both networks use private or public ("chased private") DNS resolution? | Platform team | With public resolution, the GLB forwarder already exists |
| Does the link reach `ACTIVE` using the remote PrivateLink bootstrap? | Platform team | Inferred, not shown in the tutorial |
| Does the pair fail over cleanly with no endpoint pair? | Platform team | Inferred from the API, not documented as a mode |

### 7.2 Next steps

1. Create `dr-admin-sa` and its Cloud API key in the Console.
2. Prove the admin host reaches both private REST endpoints (4.2).
3. Build the link and pair, then run the planned failover and failback test without an endpoint pair.
4. Add the endpoint pair once DNS is approved, and repeat the test through the global bootstrap.
