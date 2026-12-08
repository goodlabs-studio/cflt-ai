**CONFLUENT PLATFORM TO CONFLUENT CLOUD · MANUAL RUNBOOK**

# Migrate a CP cluster to Confluent Cloud by hand with KCP and REST calls, one wave at a time

Sriram Kannan, GoodLabs Studio · Version 0.1 · December 2026 · Draft for review with the platform team

## 1. Purpose and summary

This runbook migrates one Confluent Platform (CP) cluster to Confluent Cloud (CC) by hand. Every step is a command an engineer runs and checks. It's the sandbox rehearsal, and the fallback when the pipelines in `cc-rest-provisioning-pipeline-runbook.md` are down. The design and the reasons behind it are in `kcp-cp-to-cc-migration-guide.md`.

Each wave can mix two kinds of topic. Mirrored topics are copied by a cluster link that CP opens to CC, so consumers resume from synced offsets. New topics are created empty on CC, and their consumers start fresh after the CP backlog drains. The choice is made per topic on the wave sheet before wave 1.

Who does what:

- **Terraform** has already built the environment, PrivateLink, DNS, the Dedicated or Enterprise cluster and the Schema Registry setup. This runbook doesn't touch them.
- **REST calls** create service accounts, role bindings, new topics and catalog metadata (phases 4 to 6).
- **KCP** creates the cluster link and the mirror topics (phase 7).
- **The Confluent CLI** promotes and cleans up (phases 8 to 10).

Promote is the only step that can't be undone. Every phase before it can be rolled back without touching CP.

| Phase | What happens | Changes CC | Changes CP |
|---|---|---|---|
| **0. Collect inputs** | IDs and endpoints from Terraform | No | No |
| **1. KCP host** | Install and connectivity checks | No | No |
| **2. Assess** | Scan, plan, wave sheet | No | No |
| **3. Access mapping** | Export CP RBAC and ACLs, build the CC mapping | No | No |
| **4. Access on CC** | Service accounts, API keys, role bindings | Yes | No |
| **5. New topics** | Create empty topics | Yes | No |
| **6. Catalog metadata** | Tags and business metadata | Yes | No |
| **7. Link and mirrors** | KCP builds the link and mirror topics | Yes | Yes: link object |
| **8. Cut over** | Move consumers and producers, promote | Yes | Producers stop |
| **9. Later waves** | Add topics and groups to the existing link | Yes | No |
| **10. Close out** | Delete the link | Yes | Yes: link object |

## 2. Entry criteria

Don't start until each of these is true. The usage guide (section 2.2) explains each one.

1. The target cluster is Dedicated, or Enterprise with private networking, and Terraform has applied cleanly.
2. CP is 7.1.0 or later (the minimum for source-initiated links) on Confluent Server with an Enterprise license. `confluent.cluster.link.enable` defaults to `true` from CP 7.0.0; confirm no broker sets it to `false`.
3. ZooKeeper clusters, and clusters mid ZooKeeper to KRaft migration, have `password.encoder.secret` set on every broker.
4. CP has a SCRAM or mTLS listener KCP can use. Kerberos-only listeners aren't supported by KCP.
5. CP brokers reach the CC brokers on TCP 9092 over the private path.
6. The KCP host reaches CP brokers, CP MDS, CP Schema Registry, `api.confluent.cloud` and the CC cluster's private REST endpoint.
7. A sandbox run of this runbook has passed end to end.

## 3. Phase 0: collect inputs from Terraform

Run this where the Terraform state is readable. The output names depend on the root module.

```bash
cd infra/envs/prod
terraform output -json | jq '{organization_id, environment_id, cluster_id, rest_endpoint, bootstrap_endpoint, schema_registry_id, catalog_endpoint} | map_values(.value)'
```

Export them in the shell you'll use on the KCP host. Every later command reads these variables.

```bash
# IDs and endpoints. Not secrets.
export CC_ORG=00000000-0000-0000-0000-000000000000
export CC_ENV=env-xxxxxx
export CC_LKC=lkc-xxxxxx
export CC_REST=https://lkc-xxxxxx.<private-domain>:443        # private REST endpoint
export CC_BOOTSTRAP=lkc-xxxxxx.<private-domain>:9092
export CC_LSRC=lsrc-xxxxxx
export CC_CATALOG=https://<stream-catalog-url-or-sr-endpoint>  # Stream Catalog URL if Schema Registry PrivateLink is on
export CP_MDS=https://<mds-host>:8090

# Secrets. Read from the vault into the shell only; never write them to a file you keep.
export CLOUD_KEY=<cloud-api-key>      CLOUD_SECRET=<from-vault>     # IAM v2: service accounts, role bindings
export KAFKA_KEY=<cluster-api-key>    KAFKA_SECRET=<from-vault>     # Kafka REST v3 on the CC cluster
export CATALOG_KEY=<sr-api-key>       CATALOG_SECRET=<from-vault>   # Stream Catalog
```

`CLOUD_KEY` must belong to a principal that can create service accounts and role bindings in the environment: EnvironmentAdmin is enough for both, and OrganizationAdmin or AccountAdmin also work. `KAFKA_KEY` must be owned by a principal that can create topics and mirror topics on the cluster; CloudClusterAdmin covers it.

## 4. Phase 1: set up the KCP host

### 4.1 Install

```bash
curl -fsSL https://raw.githubusercontent.com/confluentinc/kcp/main/install.sh | KCP_VERSION=v0.11.1 sh
kcp version                       # must print v0.11.1
sudo mkdir -p /etc/kcp/creds && sudo chmod 700 /etc/kcp/creds
```

### 4.2 Check connectivity

```bash
# CP brokers, on the listener KCP will use
kafka-broker-api-versions --bootstrap-server <cp-broker>:9093 --command-config cp-kcp.properties | grep -c '^[^ ]'

# CP MDS
curl -s -o /dev/null -w 'MDS %{http_code}\n' --cacert /etc/kcp/cp-ca.pem -u kcp-link:<pw> "$CP_MDS/security/1.0/authenticate"

# CC cluster REST (private path) and CC control plane
curl -s -o /dev/null -w 'CC REST %{http_code}\n' -u "$KAFKA_KEY:$KAFKA_SECRET" "$CC_REST/kafka/v3/clusters/$CC_LKC"
curl -s -o /dev/null -w 'CC IAM %{http_code}\n'  -u "$CLOUD_KEY:$CLOUD_SECRET" "https://api.confluent.cloud/iam/v2/service-accounts?page_size=1"
```

Pass condition: the broker count matches the CP cluster, and all three HTTP checks print 200. A timeout on CC REST means the host isn't on the PrivateLink path.

## 5. Phase 2: assess

### 5.1 Scan credentials

```yaml
# apache-kafka-credentials.yaml (scan format). chmod 600; delete after the scan.
clusters:
  - id: cp-dc1                       # also the --cluster-id for kcp iac commands
    bootstrap_servers:
      - cp-broker-01.<dc-domain>:9093
      - cp-broker-02.<dc-domain>:9093
      - cp-broker-03.<dc-domain>:9093
    auth_method:
      sasl_scram:
        use: true
        username: kcp-scanner        # read-only: describe on cluster, topics, groups, ACLs
        password: <from-vault>
        mechanism: SHA512            # must match the listener; KCP doesn't infer it
        ca_cert: /etc/kcp/cp-ca.pem
    prometheus:
      url: http://<prometheus-host>:9090
```

### 5.2 Scan and plan

```bash
kcp scan clusters --source-type apache-kafka \
  --credentials-file apache-kafka-credentials.yaml \
  --state-file kcp-state.json \
  --metrics prometheus --metrics-range 30d

kcp scan schema-registry --sr-type confluent --state-file kcp-state.json \
  --url https://<cp-schema-registry>:8081 --use-basic-auth --username kcp-scanner --password <from-vault>
kcp scan self-managed-connectors --state-file kcp-state.json --cluster-id cp-dc1 \
  --connect-rest-url https://<connect-host>:8083 --use-basic-auth --username kcp-scanner --password <from-vault>
# Other auth options: --use-tls (scan self-managed-connectors) or --use-unauthenticated. Check --help for TLS flags.

kcp report plan --state-file kcp-state.json     # writes plan-inputs.yaml with open questions
# Answer plan-inputs.yaml, then re-run until it asks nothing new.
kcp report plan --state-file kcp-state.json

cp kcp-state.json "kcp-state.$(date +%Y%m%d-%H%M).json"   # back up after every scan
kcp ui                                                    # browse the inventory
```

### 5.3 Fill in the wave sheet

One row per topic. Decide the path with this table.

| Choose mirror when | Choose new when |
|---|---|
| Consumers must resume exactly where they stopped | Consumers can start fresh once the CP backlog drains |
| History matters: compacted entity topics, long retention, replay | Data is short-lived or can be rebuilt |
| Exactly-once or regulatory reporting needs an unbroken record | The topic should be renamed or repartitioned |
| Schema IDs must stay the same (use Schema Linking) | New schema IDs on CC are fine |

| Topic | Path | Wave | Producers | Consumer groups | Notes |
|---|---|---|---|---|---|
| `payments.transaction.completed` | mirror | 1 | payments-gateway | payments-settlement, payments-recon | compacted, 7-day retention |
| `payments.settlement.created` | new | 1 | payments-settlement | payments-ledger | was `settlement_events` on CP |
| `legacy.audit.tmp` | retire | none | none | none | no consumers in 30 days |

Rules for the sheet:

- A topic has one path. A topic marked mirror must not be created by phase 5.
- An app goes in the wave where all its topics are ready. An app that reads a mirrored topic and writes a new one moves both sides in the same wave.
- Producer and consumer principals come from the scan's ACLs, the MDS export in phase 3 and CP audit logs, because `kcp scan client-inventory` doesn't support CP.

Exit criteria: every topic on the CP cluster has a row with a path and a wave.

## 6. Phase 3: build the access mapping

### 6.1 Export CP access

```bash
# Kafka ACLs as KCP sees them, plus an audit report. Use the report; don't apply the Terraform.
kcp iac acls kafka generate --source-type apache-kafka --cluster-id cp-dc1 \
  --state-file kcp-state.json \
  --target-cluster-id "$CC_LKC" --target-rest-endpoint "$CC_REST" \
  --output-dir generated/acls

# Principals holding each role on the CP Kafka cluster
for role in DeveloperRead DeveloperWrite DeveloperManage ResourceOwner Operator ClusterAdmin SystemAdmin UserAdmin SecurityAdmin; do
  curl -s --cacert /etc/kcp/cp-ca.pem -u mds-admin:<pw> -H 'Content-Type: application/json' \
    -d '{"clusters":{"kafka-cluster":"<cp-kafka-cluster-id>"}}' \
    "$CP_MDS/security/1.0/lookup/role/$role" | jq -c --arg r "$role" '{role: $r, principals: .}'
done > mds-principals-by-role.jsonl

# Every role binding for each principal found above
jq -r '.principals[]' mds-principals-by-role.jsonl | sort -u | while read -r p; do
  curl -s --cacert /etc/kcp/cp-ca.pem -u mds-admin:<pw> \
    "$CP_MDS/security/1.0/lookup/rolebindings/principal/$(jq -rn --arg p "$p" '$p|@uri')" \
    | jq -c --arg p "$p" '{principal: $p, bindings: .}'
done > mds-rolebindings.jsonl
```

These calls read only. Get the CP cluster ID with `kafka-cluster cluster-id --bootstrap-server <cp-broker>:9093 --config cp-admin.properties`.

### 6.2 Map to CC

1. One CC service account (or identity pool for mTLS apps) per application. Record the mapping `CP principal → CC display name`.
2. DeveloperRead, DeveloperWrite, DeveloperManage and ResourceOwner map by name, with the same topic, group, transactional ID and subject scope.
3. CP SystemAdmin, ClusterAdmin, UserAdmin and SecurityAdmin are reviewed one by one against CC's CloudClusterAdmin, EnvironmentAdmin and OrganizationAdmin. Default to the narrowest.
4. A principal with ACLs and no role bindings gets role bindings where a role covers the grant. Keep an ACL only where no role fits, and record why.

Exit criteria: every principal in `mds-rolebindings.jsonl` and in the ACL audit report appears once in the mapping, with its CC roles and scopes.

## 7. Phase 4: create access on CC

Impact: new identities and grants on CC. No effect on CP or on running apps. Rollback: delete the role bindings and service accounts created here.

### 7.1 Service accounts

```bash
# Create one per application. Re-running creates a duplicate, so check first.
name=payments-settlement
existing=$(curl -s -u "$CLOUD_KEY:$CLOUD_SECRET" \
  "https://api.confluent.cloud/iam/v2/service-accounts?display_name=$name" | jq -r '.data[0].id // empty')
if [ -z "$existing" ]; then
  curl -s -u "$CLOUD_KEY:$CLOUD_SECRET" -H 'Content-Type: application/json' \
    -d "{\"display_name\":\"$name\",\"description\":\"Settlement service\"}" \
    https://api.confluent.cloud/iam/v2/service-accounts | jq -r .id
else
  echo "$name exists: $existing"
fi
```

### 7.2 Role bindings

```bash
SA=sa-xxxxxx                     # from 7.1
CRN_CLUSTER="crn://confluent.cloud/organization=$CC_ORG/environment=$CC_ENV/cloud-cluster=$CC_LKC/kafka=$CC_LKC"

bind() {   # bind <principal> <role> <crn_pattern>; skips if it exists
  found=$(curl -s -u "$CLOUD_KEY:$CLOUD_SECRET" -G https://api.confluent.cloud/iam/v2/role-bindings \
    --data-urlencode "principal=$1" --data-urlencode "role_name=$2" --data-urlencode "crn_pattern=$3" \
    | jq --arg c "$3" '[.data[] | select(.crn_pattern == $c)] | length')
  [ "$found" -gt 0 ] && { echo "exists: $2 $3"; return; }
  curl -s -u "$CLOUD_KEY:$CLOUD_SECRET" -H 'Content-Type: application/json' \
    -d "{\"principal\":\"$1\",\"role_name\":\"$2\",\"crn_pattern\":\"$3\"}" \
    https://api.confluent.cloud/iam/v2/role-bindings | jq -c '{id, role_name, crn_pattern}'
}

bind "User:$SA" DeveloperRead  "$CRN_CLUSTER/topic=payments.transaction.completed"
bind "User:$SA" DeveloperWrite "$CRN_CLUSTER/topic=payments.settlement.created"
bind "User:$SA" DeveloperRead  "$CRN_CLUSTER/group=payments-settlement"
bind "User:$SA" DeveloperRead  "crn://confluent.cloud/organization=$CC_ORG/environment=$CC_ENV/schema-registry=$CC_LSRC/subject=payments.*"
```

Prefix bindings: Confluent documents them only through the CLI (`confluent iam rbac role-binding create ... --prefix`). Before using a trailing `*` in a REST `crn_pattern`, create one prefix binding with the CLI, list it through `/iam/v2/role-bindings`, and copy the `crn_pattern` format it returns.

### 7.3 App API keys

Create each app's cluster and Schema Registry API keys with the Confluent CLI and put them straight into the vault. Hand them to app owners through the vault, never in a ticket.

```bash
confluent api-key create --resource "$CC_LKC"  --service-account "$SA" --description "payments-settlement kafka"
confluent api-key create --resource "$CC_LSRC" --service-account "$SA" --description "payments-settlement schema registry"
```

Exit criteria: for each app, `confluent iam rbac role-binding list --principal User:<sa-id> --environment $CC_ENV --cloud-cluster $CC_LKC` shows every binding in the mapping.

## 8. Phase 5: create new topics

Impact: empty topics appear on CC. Nothing writes to them yet. Rollback: delete them.

Create only topics marked new on the wave sheet. Never create a topic marked mirror; the mirror create in phase 7 fails if it exists.

```bash
create_topic() {   # create_topic <name> <partitions> '<configs json array>'
  code=$(curl -s -o /dev/null -w '%{http_code}' -u "$KAFKA_KEY:$KAFKA_SECRET" \
    "$CC_REST/kafka/v3/clusters/$CC_LKC/topics/$1")
  [ "$code" = 200 ] && { echo "exists: $1"; return; }
  curl -s -u "$KAFKA_KEY:$KAFKA_SECRET" -H 'Content-Type: application/json' \
    -d "{\"topic_name\":\"$1\",\"partitions_count\":$2,\"configs\":$3}" \
    "$CC_REST/kafka/v3/clusters/$CC_LKC/topics" | jq -c '{topic_name, partitions_count}'
}

create_topic payments.settlement.created 6 \
  '[{"name":"retention.ms","value":"604800000"},{"name":"cleanup.policy","value":"delete"},{"name":"min.insync.replicas","value":"2"}]'
```

To change a config on an existing topic:

```bash
curl -s -u "$KAFKA_KEY:$KAFKA_SECRET" -H 'Content-Type: application/json' \
  -d '{"data":[{"name":"retention.ms","value":"1209600000"}]}' \
  "$CC_REST/kafka/v3/clusters/$CC_LKC/topics/payments.settlement.created/configs:alter"
```

Replication factor is CC's own (3) and isn't set here. Add every topic created in this phase to the pipeline's YAML desired state in the same change, so the pipeline doesn't report it as an orphan.

## 9. Phase 6: catalog metadata

Impact: tags and metadata on CC catalog entries. No data effect. Rollback: remove the tag or metadata.

Topics show up in the catalog shortly after creation. A topic's qualified name is `<lsrc-id>:<lkc-id>:<topic>`.

```bash
# Tag definition, once per environment
curl -s -u "$CATALOG_KEY:$CATALOG_SECRET" -H 'Content-Type: application/json' \
  -d '[{"name":"PII","description":"Contains personal data","entityTypes":["kafka_topic"]}]' \
  "$CC_CATALOG/catalog/v1/types/tagdefs"

# Business metadata definition, once per environment
curl -s -u "$CATALOG_KEY:$CATALOG_SECRET" -H 'Content-Type: application/json' -d '[{
  "name":"ownership","description":"Owning team and cost center",
  "attributeDefs":[
    {"name":"owner","isOptional":"true","cardinality":"SINGLE","typeName":"string","options":{"applicableEntityTypes":"[\"kafka_topic\"]"}},
    {"name":"cost_center","isOptional":"true","cardinality":"SINGLE","typeName":"string","options":{"applicableEntityTypes":"[\"kafka_topic\"]"}}]}]' \
  "$CC_CATALOG/catalog/v1/types/businessmetadatadefs"

# Tag a topic
QN="$CC_LSRC:$CC_LKC:payments.settlement.created"
curl -s -u "$CATALOG_KEY:$CATALOG_SECRET" -H 'Content-Type: application/json' \
  -d "[{\"entityType\":\"kafka_topic\",\"entityName\":\"$QN\",\"typeName\":\"PII\"}]" \
  "$CC_CATALOG/catalog/v1/entity/tags"

# Business metadata on a topic (POST to add, PUT to update)
curl -s -u "$CATALOG_KEY:$CATALOG_SECRET" -H 'Content-Type: application/json' \
  -d "[{\"entityType\":\"kafka_topic\",\"entityName\":\"$QN\",\"typeName\":\"ownership\",\"attributes\":{\"owner\":\"payments-platform\",\"cost_center\":\"4410\"}}]" \
  "$CC_CATALOG/catalog/v1/entity/businessmetadata"
```

Mirror topics get their metadata after promote (phase 8, step 10), when the pipeline adopts them.

## 10. Phase 7: build the link and mirror topics with KCP

Impact: a link object on CP and on CC, an outbound connection from CP brokers to CC, and replication traffic on the private path. CP producers and consumers are untouched. Rollback (before promote): delete the mirror topics and the link (section 10.5).

### 10.1 Credential files

One file per slot, one auth block per file. This isn't the scan format.

```bash
umask 077
# Kafka on CP, to read the CP cluster ID
cat > /etc/kcp/creds/cp-kafka.yaml <<EOF
sasl_scram:
  username: kcp-migrator
  password: $CP_KCP_PASSWORD
  mechanism: SHA512
  ca_cert: /etc/kcp/cp-ca.pem
EOF

# CP MDS REST, to create the outbound link on CP
cat > /etc/kcp/creds/cp-mds.yaml <<EOF
basic:
  username: kcp-link
  password: $CP_MDS_PASSWORD
  ca_cert: /etc/kcp/cp-ca.pem
EOF

# CC Kafka, for the CP side of the link to connect to CC. CC uses SASL/PLAIN with an API key over TLS.
cat > /etc/kcp/creds/cc-link-kafka.yaml <<EOF
sasl_plain:
  username: $LINK_KEY
  password: $LINK_SECRET
  tls: true
EOF

# CC cluster REST, for KCP's calls to the CC Kafka REST API
cat > /etc/kcp/creds/cc-cluster.yaml <<EOF
api_key: $KAFKA_KEY
api_secret: $KAFKA_SECRET
EOF
```

`LINK_KEY` is a cluster API key for a service account with CloudClusterAdmin, or the narrower ClusterLinkConnection role, on the CC destination cluster (ACL alternative: ALTER on the cluster). The CP side of a source-initiated link connects to CC with SASL_SSL and SASL/PLAIN using that key, per Confluent's hybrid tutorial. Field names follow KCP's credential reference for v0.11.1.

### 10.2 Manifest

```yaml
# migration/cp-dc1/wave-01.yaml
apiVersion: kcp.confluent.io/v1alpha1
kind: Migration
metadata:
  name: cp-dc1-wave-01
spec:
  source:
    type: confluent-platform                  # required for mode: source; apache-kafka is refused
    bootstrapServers:
      - cp-broker-01.<dc-domain>:9093
      - cp-broker-02.<dc-domain>:9093
      - cp-broker-03.<dc-domain>:9093
    credentials: /etc/kcp/creds/cp-kafka.yaml
  target:
    type: confluent-cloud
    kafka:
      restEndpoint: https://lkc-xxxxxx.<private-domain>:443
    clusterId: lkc-xxxxxx
    clusterCredentials: /etc/kcp/creds/cc-cluster.yaml
    # cloudCredentials only needed with spec.acls, which we don't use
  clusterLink:
    name: cp-dc1-to-cc                        # one link per CP cluster, reused by later waves
    mode: source                              # CP opens the connection; no inbound rule to the data center
    sourceRest:
      endpoint: https://<mds-host>:8090
      credentials: /etc/kcp/creds/cp-mds.yaml
    destination:
      bootstrapServers:
        - lkc-xxxxxx.<private-domain>:9092
      credentials: /etc/kcp/creds/cc-link-kafka.yaml
    prefix: ""                                # can't change once the link exists
    consumerOffsetSync:
      enable: true
      groupFilters:                           # only this wave's groups
        - {name: payments-settlement, patternType: LITERAL, filterType: INCLUDE}
        - {name: payments-recon,      patternType: LITERAL, filterType: INCLUDE}
    configs:
      auto.create.mirror.topics.enable: "false"   # nothing mirrors unless a manifest names it
      acl.sync.enable: "false"                    # CP principals don't exist in CC
  topics:
    mode: mirror                              # new topics come from phase 5, not from KCP
    include:
      - payments.transaction.completed
```

### 10.3 Validate, dry run, create

```bash
kcp migration resources validate -f migration/cp-dc1/wave-01.yaml
kcp migration resources create   -f migration/cp-dc1/wave-01.yaml --dry-run | tee wave-01-dry-run.txt
# Attach wave-01-dry-run.txt to the change record and get approval, then:
kcp migration resources create   -f migration/cp-dc1/wave-01.yaml | tee wave-01-create.txt
```

The real run must create exactly what the dry run listed. If it stops part way, fix the cause and run it again; existing objects are left alone.

### 10.4 Check the link

```bash
confluent kafka link describe cp-dc1-to-cc --cluster "$CC_LKC"
confluent kafka link configuration list cp-dc1-to-cc --cluster "$CC_LKC" | grep -E 'auto.create.mirror|acl.sync|consumer.offset'
confluent kafka mirror list --link cp-dc1-to-cc --cluster "$CC_LKC"
kafka-cluster-links --list --bootstrap-server <cp-broker>:9093 --command-config cp-admin.properties
```

A source-initiated link has two halves. Confluent's hybrid tutorial creates the CC half first (`link.mode=DESTINATION`, `connection.mode=INBOUND`), then the CP half (`link.mode=SOURCE`, `connection.mode=OUTBOUND`), and link configs such as the offset filter live on the CC half. KCP's docs don't say how it splits the manifest across the halves, so read the configs back from the CC side as above, and check the CP half shows `link.mode=SOURCE`.

Exit criteria: the link is healthy on both sides, the CC half shows `link.mode=DESTINATION` and the CP half `link.mode=SOURCE`, `auto.create.mirror.topics.enable` and `acl.sync.enable` read `false` on the CC half, every mirror topic is `ACTIVE` with zero lag on every partition for 24 hours, and each group in the filter has committed offsets on CC.

### 10.5 Rollback before promote

```bash
confluent kafka topic delete payments.transaction.completed --cluster "$CC_LKC"   # deletes the mirror topic
confluent kafka link delete cp-dc1-to-cc --cluster "$CC_LKC"                      # only if no other wave uses it
kafka-cluster-links --delete --link cp-dc1-to-cc --bootstrap-server <cp-broker>:9093 --command-config cp-admin.properties
```

CP data and offsets are untouched.

## 11. Phase 8: cut over a wave

Run mirrored and new topics in the same window when an app spans both. Before the window, confirm phases 4 to 7 are done and app owners have their CC keys from the vault.

### 11.1 Mirrored topics

Impact: a consumer pause per group and a producer pause per topic, usually minutes. Rollback before step 7: stop on CC, restart on CP from CP offsets.

1. Stop each consumer group of the wave on CP. Confirm it has no members: `kafka-consumer-groups --describe --group payments-settlement --bootstrap-server <cp-broker>:9093 --command-config cp-admin.properties`.
2. Wait two offset sync intervals and compare offsets: `confluent kafka mirror describe payments.transaction.completed --link cp-dc1-to-cc --cluster "$CC_LKC"` and the CP group's committed offsets.
3. Remove the group from the link's offset sync filter, so the link stops overwriting what the consumer commits on CC (section 12.2 shows the call).
4. Start the consumer on CC.
5. Stop every producer of the topic on CP and remove its CP write access.
6. Wait at least the producers' `delivery.timeout.ms`. Read the CP log-end offsets twice, 5 minutes apart. Continue only when they match and mirror lag is zero.
7. Promote: `confluent kafka mirror promote payments.transaction.completed --link cp-dc1-to-cc --cluster "$CC_LKC"`. Wait for `STOPPED`.
8. Start producers on CC.

### 11.2 New topics

Impact: consumers of the topic stop for the length of the CP backlog drain. Rollback before step 4: restart producers on CP.

1. Stop every producer of the CP topic.
2. Let the CP consumers drain to zero lag: `kafka-consumer-groups --describe --group payments-ledger ...`.
3. Stop the CP consumers.
4. Start producers on CC against the new topic name.
5. Start consumers on CC. A group new to CC has no committed offsets, so it starts from `auto.offset.reset`; set `earliest` so nothing written in step 4 is skipped.

If the drain takes longer than the window allows, run the consumer against both clusters until the CP side is empty, and accept that the app owns the dedupe.

### 11.3 After promote

9. Confirm on CC that each promoted topic accepts writes and each consumer group advances.
10. Add the promoted topics to the pipeline's YAML desired state with the settings they have on CC. Run the pipeline in plan mode. It must show no topic changes. Then apply, which adds their tags and business metadata.

Promote is the point of no return. After it, fix forward on CC.

## 12. Phase 9: later waves on the same link

KCP never changes an existing link. A later wave reuses `cp-dc1-to-cc` in two steps.

### 12.1 Add the wave's mirror topics

Write `wave-02.yaml` with the same `source`, `target` and `clusterLink` blocks and the new topics under `topics.include`. Run validate, dry run and create as in 10.3. KCP reports the link as existing and creates only the missing mirror topics. Or create the mirror directly:

```bash
curl -s -u "$KAFKA_KEY:$KAFKA_SECRET" -H 'Content-Type: application/json' \
  -d '{"source_topic_name":"payments.refund.issued"}' \
  "$CC_REST/kafka/v3/clusters/$CC_LKC/links/cp-dc1-to-cc/mirrors"
```

### 12.2 Change the offset sync filter

The filter is a link config. Set the whole list each time: add the new wave's groups and drop groups already cut over.

```bash
FILTERS='{"groupFilters":[
  {"name":"payments-refunds","patternType":"LITERAL","filterType":"INCLUDE"}
]}'
curl -s -X PUT -u "$KAFKA_KEY:$KAFKA_SECRET" -H 'Content-Type: application/json' \
  -d "$(jq -n --arg v "$FILTERS" '{data:[{name:"consumer.offset.group.filters", value:$v}]}')" \
  "$CC_REST/kafka/v3/clusters/$CC_LKC/links/cp-dc1-to-cc/configs:alter"

confluent kafka link configuration list cp-dc1-to-cc --cluster "$CC_LKC" | grep consumer.offset.group.filters
```

> **Recommendation for the platform team:** prove the later-wave steps in the sandbox before wave 2. To test: run wave 1 with one topic and one group, then add a second topic with a `wave-02.yaml` and change the filter with the call above. Pass condition: the dry run lists only the new mirror topic, the link config shows only the second group, and the first group's offsets on CC stop changing.

## 13. Phase 10: close out

After the last mirrored wave on a link is promoted:

```bash
confluent kafka mirror list --link cp-dc1-to-cc --cluster "$CC_LKC"            # every topic STOPPED
confluent kafka link delete cp-dc1-to-cc --cluster "$CC_LKC"
kafka-cluster-links --delete --link cp-dc1-to-cc --bootstrap-server <cp-broker>:9093 --command-config cp-admin.properties
rm -f /etc/kcp/creds/*.yaml apache-kafka-credentials.yaml
```

Revoke the CC API keys used by KCP and the link, and the CP principals created for KCP. Keep `kcp-state.json` and the dry-run and create outputs with the change records.

## 14. Failure modes

| Symptom | Cause | Fix |
|---|---|---|
| `validate` rejects `mode: source` | `spec.source.type` is `apache-kafka` | Set it to `confluent-platform` |
| KCP rejects a credential file | Scan-format file used for a migration slot | Use the one-block-per-file format in 10.1 |
| Mirror create fails, topic exists | Phase 5 or an app created it | If empty and unused, delete it on CC and re-run; otherwise move the topic to the new path |
| Role binding call returns 403 | `CLOUD_KEY` lacks the role | Use a key whose principal is EnvironmentAdmin or higher on the environment |
| Kafka REST calls time out | Host isn't on the PrivateLink path | Fix routing and private DNS; don't open public access |
| Catalog calls return 404 for a new topic | Topic not in the catalog yet, or wrong endpoint with Schema Registry PrivateLink | Wait and retry; use the Stream Catalog URL |
| Mirror lag won't reach zero | Bandwidth, CP broker load, or one large partition | Don't open the window; spread the first copy over days or start from a later offset |
| Promote stuck in `PENDING_STOPPED` | Promote must roll back group offsets, which it can't while consumers on CC use a group still in the offset filter. Otherwise a link error (Confluent's example: credentials) | Remove the group from the filter (12.2) and check the link's state-transition errors. `failover` forces `STOPPED` but drops promote's guarantees; some messages are reprocessed. Don't delete the link meanwhile |
| Link down during the window | Network or credentials | If not restored in the window, restart CP producers, move consumers back and close the window |

## 15. Open questions

| Question | Owner | Why it matters |
|---|---|---|
| **Who owns `LINK_KEY`?** | Platform team | Confluent documents CloudClusterAdmin or ClusterLinkConnection on the destination. Pick the service account and scope ClusterLinkConnection to the link if the platform team wants least privilege. |
| **Does KCP v0.11.1 accept the link `configs` keys in 10.2?** | GoodLabs, in the sandbox | They aren't reserved, but the docs don't show them. |
| **Which CP principals are Kerberos-only?** | CP platform team | They need a SCRAM or mTLS principal for KCP and the link. |
| **Is Schema Registry PrivateLink on?** | Platform team | Sets `CC_CATALOG`. |

## 16. Next steps

1. GoodLabs runs this runbook end to end in the sandbox with one mirrored topic, one new topic and one app that uses both.
2. GoodLabs records timings for each phase and the later-wave test in 12.2.
3. Platform team confirms the role for `LINK_KEY` and the CI keys.
4. App owners confirm the wave sheet for wave 1.
