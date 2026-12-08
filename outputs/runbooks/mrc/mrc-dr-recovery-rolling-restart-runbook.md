---
title: MRC DR Recovery — Rolling Restart & URP Checks
subtitle: Bringing brokers and dependent components back online safely after an upgrade or a DR event
audience: Confluent Platform operators recovering a Multi-Region Cluster, on VMs or on Confluent for Kubernetes (CFK)
validated: 2026-09-22 — general Kafka/MRC operational practice, not tied to a specific doc fetch; cross-check against wiki/patterns/dr-multi-region-cluster.md for your organization's DR backend. 2026-11-25: CFK section checked against docs.confluent.io/operator/current (co-multi-region, co-manage-topics, co-configure-misc, co-configure-rack-awareness) and the CP multi-region doc, then tested end to end on a local 3-region kind sandbox (CFK 3.4.1, CP 8.4.1); items marked Docs are not tested
confidence: high
related-canon: wiki/patterns/dr-multi-region-cluster.md
---

# MRC DR Recovery — Rolling Restart & URP Checks

**Purpose:** High-level steps for bringing MRC components back online after they've gone down —
whether from a planned upgrade or an actual DR event — without turning a recovery into a second
outage.

## Core rule: rolling, never bulk

Every multi-instance component (brokers, Schema Registry, Connect, Control Center) comes back
**one node at a time**, with a health check gate between each one. Bringing several nodes back
simultaneously means you have no fallback if the next one doesn't come up cleanly.

## Recovery order

1. **Brokers/controllers first** — everything else depends on the cluster being healthy.
2. **Schema Registry next** — Connect and client apps depend on it being reachable.
3. **Kafka Connect next.**
4. **Downstream consumers/apps last**, once the tiers they depend on are confirmed stable.

## Bringing a broker back — the URP gate

1. Know your baseline before you start: normal URP count for this cluster is effectively zero
   outside of active recovery — confirm that's actually the state before the event, not just
   assume it.
2. Start the first broker. Wait until its partitions are fully caught up and back in the ISR —
   i.e. URPs return to baseline — before touching the next broker.
3. Don't restart the next node while the previous one is still under-replicated. Doing so
   stacks reduced fault tolerance on reduced fault tolerance — a second issue during that window
   can turn a controlled recovery into real unavailability.
4. **MRC-specific nuance:** a clean URP count only confirms replicas caught up — it doesn't
   confirm leadership is back where you want it. If an observer was promoted during the event,
   check observer/ISR status too, not just URPs, before considering that DC "recovered."

## Bringing Schema Registry / Connect back

- Schema Registry: always keep at least one leader-eligible node up throughout — bring the
  second node back once the first is confirmed serving both reads and writes cleanly.
- Connect: bring workers back gradually rather than all at once, and let each rebalance settle
  (tasks reassigned, none stuck) before adding the next worker — piling up several
  near-simultaneous rebalances makes it hard to tell which restart caused a given task failure.

## DR-specific: make failback a deliberate step

With Kafka's defaults, failback is automatic. `auto.leader.rebalance.enable` is `true` by default, so once the recovered DC's brokers rejoin the ISR, the controller moves leadership back to the preferred replicas within one `leader.imbalance.check.interval.seconds` (300 seconds by default). We saw this in the 2026-11-25 sandbox: stretched-topic and `__consumer_offsets` leaders were back in the rebuilt region about five minutes after its brokers rejoined, with nobody running an election. To make failback a deliberate step, set `auto.leader.rebalance.enable=false` before the event, then run preferred leader election yourself (`kafka-leader-election --bootstrap-server <bootstrap> --election-type PREFERRED --all-topic-partitions`). On a KRaft cluster, set it on the **controllers**. The controller runs the imbalance check, and setting it only on brokers did nothing in the sandbox: the controllers kept the default and leaders failed back within a minute of the rebuilt region rejoining. With it set on the controllers, leaders stayed in the surviving region for the full 7 minutes we watched. Set it on the brokers too, so the value is the same everywhere. To roll back, set it to `true`. Leaders then return to their preferred replicas at the next check.

- Confirm the recovered DC has been stable and fully caught up for a soak period before
  initiating failback, not the moment it rejoins the ISR.
- Move leadership back deliberately (preferred leader election) rather than letting it happen
  implicitly — avoids flapping if the recovered DC isn't actually stable yet.
- Failback timing is a business decision as much as a technical one — confirm with stakeholders
  before moving production traffic back, not just when the cluster is technically healthy.

## Post-recovery validation

- Partition leaders are back on the intended DC (if failback was performed).
- Consumer lag has drained back to normal across all consumer groups.
- No clients, connectors, or SR configs are still pointed at DR-only endpoints.
- URP count and ISR sizes match pre-event baseline across the whole cluster, not just the nodes
  you touched.

## Running this on CFK

The Kafka-level rules above don't change on CFK. Observer promotion, the URP gate, ISR checks and failback work the same way. What changes is who restarts pods and who owns topic state. Each region runs its own CFK operator, and each operator sees only its own Kubernetes cluster. No operator has a view of the whole MRC, so every cross-region ordering decision is yours.

Statements marked **Tested** were run on 2026-11-25 in a local sandbox with this setup:
- CFK 3.4.1 and CP 8.4.1
- three kind clusters (east, west, central)
- 2, 2 and 1 brokers
- one KRaft controller per region, static quorum
- flat pod networking
- 2.5-DC placement: two sync replicas each in east and west, one observer in central, `observerPromotionPolicy: under-min-isr`

The sandbox had no RBAC, no mTLS and no real WAN latency. Everything else comes from the CFK docs (docs.confluent.io/operator/current, last updated 2026-11-19) and is marked as such.

### Set the regions up so recovery can work

These settings have to be in place before the first incident. None of them can be added safely during one.

**Rack awareness isn't automatic.** Tested: without `spec.rackAssignment`, CFK set `broker.rack` to a per-pod value (`0`, `1`), not the region. Region placement constraints then match nothing. The CFK multi-region doc reads as if the region label is picked up automatically. It isn't. Every region's Kafka CR needs all of this:

```yaml
spec:
  rackAssignment:
    nodeLabels: [topology.kubernetes.io/region]   # broker.rack = this node label
  oneReplicaPerNode: true                         # required: one broker per node, so size node pools to broker count
  podTemplate:
    serviceAccountName: kafka                     # needs get/list on nodes and pods (ClusterRole + binding)
```

Check with `kubectl exec <kafka-cr-name>-0 -- grep broker.rack /opt/confluentinc/etc/kafka/kafka.properties` in every region before creating any topic.

**Internal topics need explicit placement and RF.** Tested: CFK derives `offsets.topic.replication.factor` and the other internal-topic RFs from each region's own Kafka CR. With fewer than 3 brokers per region, `__consumer_offsets` came out at RF 1 on a single broker. With 3 or more per region you get RF 3, but still no MRC placement. The CP multi-region doc defines default placement only for normal topics, consumer offsets and the transaction log. Every other internal topic needs its RF set by hand. Put this in every region's Kafka CR:

```yaml
  configOverrides:
    server:
      # MRC placement for new topics, consumer offsets and the txn log (same JSON as your stretched topics)
      - confluent.log.placement.constraints=<placement-json>
      - confluent.offsets.topic.placement.constraints=<placement-json>
      - confluent.transaction.state.log.placement.constraints=<placement-json>
      # no default placement exists for these: set RF high enough to span regions
      - confluent.license.topic.replication.factor=3
      - confluent.metrics.reporter.topic.replicas=3
      - confluent.balancer.topic.replication.factor=3
```

Tested: with this in place, `__consumer_offsets` was created with RF 5 (2 east, 2 west, 1 observer in central).

**Prefer dynamic KRaft quorum for new builds.** Tested: a KRaft controller rebuilt on an empty disk rejoined the static quorum as a voter and caught up. Nothing flagged that it had lost its log. A static quorum can't detect a voter that lost its data, and that's the case dynamic quorum's directory IDs exist for. The CFK docs recommend dynamic quorum for new MRC deployments. On an existing static quorum, rebuild only one region's controller at a time, and check the rebuilt voter is caught up (`kafka-metadata-quorum describe --replication`, lag 0) before touching anything else.

**Some CR values can never change.** The `platform.confluent.io/broker-id-offset` annotation and the Kafka CR's `dependencies.kRaftController` reference are fixed after creation. Rebuilding a region must reuse the exact original values and the shared `spec.clusterID`. The CFK docs warn that changing the KRaft dependency causes data loss. Keep every region's KRaft and Kafka CRs in Git.

### Rolling restarts: one region at a time

Tested: before restarting each pod, CFK queries URPs for the partitions on its own brokers and refuses to roll while any exist. That includes URPs caused by a broker down in another region. With one west broker paused, an east config change was held with `2 brokers reported under replicated partitions` and both east pods were left alone. About 10 seconds after the URPs cleared, the roll continued on its own. CFK also waits a fixed 60 seconds after a pod is Ready before moving to the next one. Under continuous `acks=all` load on the stretched topic, an east roll caused only `NOT_LEADER_OR_FOLLOWER` retries and no `NotEnoughReplicas`.

Still roll one region at a time. Each operator runs its pre-check on its own, so two regions that start rolling at the same moment can both pass it. That's inference, not tested, and the CFK multi-region doc states the one-region rule directly. GitOps is the usual way the rule gets broken: a CR change synced to all regions at once becomes a parallel multi-region roll, because CFK restarts pods as soon as a CR changes. On VMs, editing a config and restarting are separate steps. On CFK they're one step.

1. Before any upgrade or config change, turn off automatic sync for every region's Kafka and KRaft apps, or put them in explicit waves (ArgoCD `RollingSync`, Fleet partitions).
2. Apply the change to one region with `kubectl --context <region>`.
3. Watch that region's roll finish, then run the URP gate for the whole cluster, not only the region you changed.
4. Move to the next region only after the gate passes.

```bash
# Watch one region's roll. CFK manages brokers as a StatefulSet named after the Kafka CR.
kubectl --context <region> -n <namespace> rollout status statefulset/<kafka-cr-name>

# Cluster-wide gates, run from any broker pod. Both must return nothing before the next region.
kubectl --context <region> -n <namespace> exec <kafka-cr-name>-0 -- \
  kafka-topics --bootstrap-server <internal-bootstrap>:9071 \
  --command-config /path/to/admin.properties --describe --under-replicated-partitions
kubectl --context <region> -n <namespace> exec <kafka-cr-name>-0 -- \
  kafka-topics --bootstrap-server <internal-bootstrap>:9071 \
  --command-config /path/to/admin.properties --describe --under-min-isr-partitions
```

### Recovery order maps to CRs

The recovery order from this runbook becomes an order of CRs per region: `KRaftController` and `Kafka` first, then `SchemaRegistry`, then `Connect`, then application workloads. Connect workers in an MRC talk to each other over external access (`enableExternalInterInstance: true`), so a Connect pod can be running while its load balancer or route is still unhealthy. Check the endpoint, not just the pod state, before you add the next worker.

If the metadata quorum is lost because a region took too many KRaft controllers with it, don't improvise. Follow the CFK procedure "Disaster Recovery for Multi-Region KRaft Clusters" (`co-disaster-recovery`), which rebuilds the quorum from the surviving region.

### What losing a site does to each topic shape

Recovery through CRs restores configuration, not data. Whether a topic survives depends only on where its replicas were. Tested, with east as the lost site:

| Topic shape | Site outage, site returns with its disks | Site lost, rebuilt from the same CRs on empty disks |
|---|---|---|
| Stretched (2 east + 2 west sync, observer in central, `under-min-isr` promotion, `min.insync.replicas=3`) | The observer was promoted into the ISR, leaders moved to west, and `acks=all` produce continued (500 records written during the outage). When east returned, its replicas caught up. | Same during the outage. After the rebuild, east replicas were re-created from west. ISR was full and all 3,500 records were intact. |
| Single site (2 replicas, both in east) | Offline: no leader, produce times out. The topic CR in the surviving region goes to `ERROR`. When east returned, the topic came back with all 3,000 records and the CR went back to `CREATED` by itself. | Offline during the outage. After the rebuild it came back **online and empty**: full ISR, CR `CREATED`, end offsets 0. All 3,000 records were lost, and nothing reported it. |

The empty single-site topic wasn't recreated. It kept the same topic ID, and the partition epochs continued from before. The rebuilt brokers reused broker IDs 0 and 1 on new disks, and the controller made one of those empty replicas leader. Neither CFK nor Kafka flagged the loss.

Consumer groups then misbehave. Committed offsets survive in the stretched `__consumer_offsets`, but they point into a log that no longer exists:
- On a partition whose committed offset (972) was past the new end, the consumer hit offset-out-of-range and reset per `auto.offset.reset`.
- On a partition whose committed offset (28) was still inside the new log, the consumer resumed at 28 and silently skipped the first 28 records written after the rebuild.

> **Recommendation for the platform team:** keep a list of every topic that isn't stretched, and treat those topics as having no DR. After a site rebuild, before their consumers restart:
> 1. Confirm each one's end offsets against the pre-event baseline.
> 2. Reset the consumer groups with `kafka-consumer-groups --reset-offsets --to-earliest --execute`.
> 3. Tell the owning app teams the data is gone.
>
> Better: don't run single-site topics on an MRC unless the data can be replayed from a source system. To test: on a staging MRC, lose and rebuild one region. Pass condition: every non-stretched topic is caught by the baseline comparison before any consumer of it starts.

### Topic CRs: exactly one region owns them

Topics live in the KRaft metadata, not in Kubernetes. When a region is lost, its `KafkaTopic` CRs go with its etcd, but the topics stay in the cluster. Nobody deleted the CRs, so CFK never ran its delete step. Run topic management from exactly one region at a time. Keep the manifests in Git and point GitOps at the owning region only. Don't re-apply topic CRs in a rebuilt region.

When the surviving region applies the same CRs during a failover, the operator adopts the existing topics. Tested: no recreate, same topic ID, offsets unchanged. Field by field:

| CR field or state | What the owning region's operator does | Source |
|---|---|---|
| `spec.replicas` together with `confluent.placement.constraints` at creation | Rejected. Admin REST returns `Both replicationFactor and confluent.placement.constraints are set` (40002) and the CR goes to `ERROR`. Leave `spec.replicas` out of any CR that sets placement. CFK then reports the RF derived from placement in the CR status. | Tested |
| Topic exists and is online | Adopted. No delete, no recreate. | Tested |
| Keys in `spec.configs` | Written to the topic on every reconcile. A `retention.ms` change made through the CLI during the outage was reverted on the next re-sync. | Tested |
| Configs not in the CR | Left as they are. A CLI-set `max.message.bytes` survived. With `platform.confluent.io/enable-drift-correction: "true"`, configs missing from the CR are reset to their defaults. | Tested |
| Topic exists but is offline | The CR goes to `ERROR` after partition listing times out (`50003`). No recreate, no delete. The CR returns to `CREATED` by itself once the topic is back online. | Tested |
| `spec.partitionCount` higher than live | Partitions increase (CFK 3.2+). | Docs |
| `spec.partitionCount` lower than live | Decrease isn't supported. | Docs |
| `spec.replicas` added to an existing placement-constrained topic | Placement wins. With the RF-change API off (the default), CFK's request is refused, but the CR still shows `CREATED`. With the API on (set on the KRaft controllers), SBC accepted the change as pending. After about 13 minutes of metrics warm-up it refused: `placement constraints pin every partition to 5 replicas`. CFK logged `RF change finished` and stopped tracking. The topic kept all 5 replicas. The CR still says 3 while its status shows 5, so the CR no longer matches the topic. | Tested |

> **Recommendation for the platform team:** make every `KafkaTopic` CR a complete description of the live topic: all configs and the placement JSON, and never `spec.replicas` when placement is set. Then a failover re-apply changes nothing. Leave `confluent.balancer.replication.factor.change.enabled` off on MRC clusters. SBC runs on the KRaft controllers, so that's where the flag takes effect. Setting it on brokers alone did nothing in the sandbox. Every region's topic CRs need `kafkaRestClassRef`, or a `KafkaRestClass` named `default` in the namespace. Without one, CFK can't track RF changes, and on an RBAC cluster it can't reconcile at all. Make no topic changes outside the CRs. Any out-of-band change to a key the CR sets is reverted the first time the owning region re-syncs.

### Failback on CFK: neutralize the stale topic CRs first

When the failed region comes back with its etcd, it still holds its original `KafkaTopic` CRs. Tested, with all three behaviors observed:
- **Stale CRs with no changes push nothing on their own.** After east returned and its operator restarted, east's stale CRs didn't touch the topics. Without drift correction, CFK compares a CR against its own last-applied state, not against the live topic.
- **Drift correction turns a stale CR into a writer.** With drift correction on east's stale CR, the next check reverted a `retention.ms` change made through the west-owned CR. It also removed a config that wasn't in the stale CR. With drift correction on in both regions, the two operators kept overwriting each other: 9 opposing corrections in 3 minutes at a 30-second interval.
- **Deleting a CR deletes the topic.** Deleting a `KafkaTopic` CR while its operator runs deletes the topic in Kafka. In an MRC that's one cluster, so the topic is gone in every region. Someone tidying up duplicate CRs with `kubectl delete kafkatopic` in the recovered region deletes production topics.

Turn on drift correction only for CRs in the owning region. Before ownership moves to another region, turn it off on the old owner's CRs.

Bring the recovered region back in this order. Tested end to end:

1. As soon as its API server answers, scale the recovered region's CFK operator to zero. The operator reconciles as soon as its pod is up, so this is a race. If you control the restart, keep the operator deployment down until this step is done.
2. Let the recovered region's KRaft and Kafka pods come back from their StatefulSets. Apply the URP and observer gates from this runbook as usual.
3. Remove the finalizers from the stale `KafkaTopic` CRs, then delete them. With the operator at zero and no finalizer, Kubernetes removes the CR without CFK deleting the topic.
4. Scale the operator back up. Topic ownership stays with the region that owned it during the outage, unless you move it deliberately as a separate change.

```bash
# 1. Stop the recovered region's operator from reconciling.
kubectl --context <recovered-region> -n <operator-namespace> scale deployment confluent-operator --replicas=0

# 3. Drop the stale topic CRs without touching the topics.
for t in $(kubectl --context <recovered-region> -n <namespace> get kafkatopic -o name); do
  kubectl --context <recovered-region> -n <namespace> patch "$t" --type=merge -p '{"metadata":{"finalizers":[]}}'
  kubectl --context <recovered-region> -n <namespace> delete "$t" --wait=false
done

# 4. Re-enable the operator.
kubectl --context <recovered-region> -n <operator-namespace> scale deployment confluent-operator --replicas=1
```

Tested: after this sequence the CRs were gone, both topics and their data were intact from every region, and the restarted operator logged nothing about them.

`platform.confluent.io/block-reconcile` doesn't replace this path. Tested: with the annotation set, `kubectl delete` left the CR stuck in Terminating with its finalizer and kept the topic. That holds the deletion but doesn't finish it. Removing the annotation would presumably let the operator complete the delete; that part is inference, not tested. Use it only as a short hold, then clear the finalizer.

### Rebuilding a lost site from CRs

1. Recreate the region's Kubernetes cluster and restore its network to the other regions, either pod routing and DNS or external access. Check DNS and TCP from a pod in each surviving region before you install anything.
2. Install CFK. Apply the region's `KRaftController` and `Kafka` CRs from Git unchanged: same `clusterID`, quorum voters, broker-ID offsets and KRaft dependency. Don't apply topic CRs here.
3. Gate on the quorum: `kafka-metadata-quorum describe --replication` shows the rebuilt controller as a follower with lag 0. The old directory IDs of the rebuilt brokers stay listed as observers. Tested; we saw no effect from them.
4. Gate on the data: URPs back to zero and observers back out of the ISR. Stretched topics re-replicate from the surviving regions without intervention.
5. Run the single-site topic check from the section above before any of those topics' consumers start.
6. Expect leadership to fail back automatically within about 5 minutes, unless `auto.leader.rebalance.enable=false` is set in the `KRaftController` CR. Setting it in the `Kafka` CR alone has no effect (tested).

### CFK additions to post-recovery validation

- `broker.rack` in every region matches the region label.
- Exactly one region holds `KafkaTopic` and `ConfluentRolebinding` CRs for the cluster. Check with `kubectl --context <region> get kafkatopic,confluentrolebinding -A` in every region.
- Every remaining `KafkaTopic` CR shows `CREATED`. The status alone isn't proof: a refused RF change and an empty rebuilt topic both showed `CREATED` in the sandbox.
- Single-site topics' end offsets match the pre-event baseline, and their consumer groups have been reset if they don't.
- Drift correction is on only in the owning region.
- GitOps automatic sync is back on, with region waves still in place, and it targets topic CRs in the owning region only.
- Operator versions match across regions, or the version skew is a known part of a staged upgrade.

## Caveats

- These are general MRC recovery principles — org-specific DR mechanics (observer promotion
  policy, failover/failback tooling) live in the linked DR pattern; check that for the actual
  automation your organization uses before executing.
- A "clean" URP count during a rolling restart is a necessary gate, not a sufficient one —
  always pair it with an ISR/ observer status check on an MRC before calling a node fully
  recovered.

## Related

- [DR — Multi-Region Cluster](../../../wiki/patterns/dr-multi-region-cluster.md) — the 2.5-cluster
  MRC DR pattern (replica placement, observer promotion, failover/failback mechanics) this
  runbook assumes
- [CFK Multi-Region Deployment](https://docs.confluent.io/operator/current/co-multi-region.html): per-region operators, networking modes, rolling-restart sequencing
- [CFK Manage Kafka Topics](https://docs.confluent.io/operator/current/co-manage-topics.html) and [CFK annotations](https://docs.confluent.io/operator/current/co-configure-misc.html): `KafkaTopic` behaviour, drift correction, config reset, block-reconcile
