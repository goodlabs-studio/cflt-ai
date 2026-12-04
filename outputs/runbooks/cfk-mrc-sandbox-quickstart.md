# CFK multi-region cluster sandbox: quickstart

GoodLabs Studio · Tool guide · 2026-11-25 · Tested on macOS (Apple silicon), Docker Desktop

## 1. Purpose and summary

`outputs/tools/cfk-mrc-sandbox/cfk-mrc-sandbox.sh` builds a local 2.5-DC Multi-Region Cluster on Confluent for Kubernetes (CFK) in about 10 minutes. Three kind clusters stand in for three regions, each with its own CFK operator, joined by flat pod networking and cross-cluster DNS. It's the same build used for the 2026-11-25 site-loss and topic-CR tests in `mrc-dr-recovery-rolling-restart-runbook.md`. The GitOps layout for real clusters is in `outputs/tools/cfk-mrc-gitops/`. Use it to reproduce those results or to test a CR change before it goes near a real cluster.

Everything runs on local Docker. The script uses its own kubeconfig (`~/.cfk-mrc-sandbox/kubeconfig`), so it can't touch your other contexts. Never point it at a client or production cluster.

| Region | Kind nodes | KRaft controller | Brokers | Role |
|---|---|---|---|---|
| east | 1 control plane + 2 workers | 1 (node 9990) | 2 (IDs 0, 1) | Full region: 2 sync replicas |
| west | 1 control plane + 2 workers | 1 (node 9992) | 2 (IDs 100, 101) | Full region: 2 sync replicas |
| central | 1 control plane + 1 worker | 1 (node 9994) | 1 (ID 200) | Tiebreaker: quorum voter + observer |

Versions default to CFK 3.4.1 (chart `0.2038.24`), CP 8.4.1 and kind node `v1.33.1`. Override them with the `CFK_CHART_VERSION`, `CP_VERSION`, `INIT_VERSION` and `KIND_NODE_IMAGE` environment variables.

## 2. Prerequisites

- Docker Desktop with at least 12 GiB of memory. The sandbox uses about 10 GiB across 8 node containers.
- `kind`, `kubectl` 1.31 or later (Docker Desktop's is fine), and `helm`. Install with `brew install kind helm`.
- Internet access to Docker Hub and `packages.confluent.io`. The first run pulls about 2 GB per node.

## 3. Quickstart

```bash
cd outputs/tools/cfk-mrc-sandbox
./cfk-mrc-sandbox.sh up              # ~10 min: 3 clusters, networking, CFK, KRaft + Kafka; waits for Ready
./cfk-mrc-sandbox.sh topics east     # stretched + east-only sample topics, owned by east
./cfk-mrc-sandbox.sh status          # quorum leader, brokers with racks, topic layout

export KUBECONFIG=$(./cfk-mrc-sandbox.sh kubeconfig)
kubectl --context kind-mrc-east -n east get kafka,kraftcontroller,kafkatopic
```

Run Kafka CLI commands inside a region. `$B` is that region's bootstrap address:

```bash
./cfk-mrc-sandbox.sh kx west 'kafka-topics --bootstrap-server $B --describe --topic orders.stretched'
./cfk-mrc-sandbox.sh kx east 'kafka-producer-perf-test --topic orders.stretched --num-records 3000 \
  --record-size 200 --throughput -1 --producer-props bootstrap.servers=$B acks=all'
./cfk-mrc-sandbox.sh kx west 'kafka-get-offsets --bootstrap-server $B --topic "orders.*"'
```

Tear everything down when you're done. Nothing is left behind except the cached chart and cluster ID in `~/.cfk-mrc-sandbox`:

```bash
./cfk-mrc-sandbox.sh down
```

## 4. Simulating site loss

| Command | What it simulates | What survives |
|---|---|---|
| `pause-site <region>` | Outage: the region's nodes freeze | Everything: etcd, CRs, disks |
| `resume-site <region>` | The region comes back | The operator process wasn't restarted. To simulate a real recovery, also run `kubectl -n <region> rollout restart deploy confluent-operator`. |
| `kill-site <region>` | Total loss: the kind cluster is deleted | Nothing in that region: etcd, topic CRs and broker disks are gone |
| `rebuild-site <region>` | Recreate the lost region from the same CRs | Same cluster ID, offsets and voters. Topic CRs are not re-applied, per the single-owner rule. |

A typical test of losing the region that owns the topics:

```bash
./cfk-mrc-sandbox.sh kill-site east
./cfk-mrc-sandbox.sh kx west 'kafka-topics --bootstrap-server $B --describe --topic orders.stretched'   # observer in ISR
./cfk-mrc-sandbox.sh topics west          # move topic ownership: re-apply the same CRs from west
./cfk-mrc-sandbox.sh rebuild-site east
./cfk-mrc-sandbox.sh kx west 'kafka-get-offsets --bootstrap-server $B --topic "orders.*"'           # east-only topic is now empty
```

## 5. What the build does, and why

- **Separate CIDRs per region.** Pod CIDRs `10.10`, `10.20` and `10.30.0.0/16`, service CIDRs `10.110`, `10.120` and `10.130.0.0/16`. Flat pod networking needs non-overlapping ranges.
- **Cross-region routes.** Every node gets a route to every other region's per-node pod CIDR. `wire` rebuilds them after a rebuild, because node IPs can change.
- **Cross-cluster DNS.** CoreDNS is exposed on NodePort 30053, and each region forwards `<other-region>.svc.cluster.local` to it. That lets brokers resolve `kafka-0.kafka.west.svc.cluster.local` from east.
- **Images pulled on each node with `crictl`.** `kind load docker-image` fails on multi-arch images with `content digest not found`.
- **One generated KRaft cluster ID** in `~/.cfk-mrc-sandbox/cluster-id`. The CRD requires exactly 22 characters and rejects any change after creation.
- **Rack awareness configured explicitly** (`rackAssignment`, service account, `oneReplicaPerNode`). Without it, `broker.rack` is a pod ordinal.
- **MRC placement defaults and internal-topic RF set explicitly.** CFK sizes internal topics from each region's own broker count, which gave RF 1 here.
- **`auto.leader.rebalance.enable=false` by default, on the controllers and the brokers.** In KRaft the controller runs the imbalance check, so the broker setting alone does nothing. Set `AUTO_LEADER_REBALANCE=true` before `up` to reproduce the automatic failback test.
- **SBC's RF-change API off by default**, set on the KRaft controllers, which is the only place it takes effect. Set `SBC_RF_CHANGE=true` before `up` to reproduce the `spec.replicas` test.

## 6. Limits

The sandbox runs on one host, so there's no WAN latency, and cross-region produce latency here says nothing about production. It has no RBAC, no mTLS and no external access. It uses a static KRaft quorum. The CFK docs recommend dynamic quorum for new MRC builds, and that isn't covered here. Schema Registry, Connect and Control Center aren't deployed. Add their CRs per region if a test needs them.

## 7. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `kubectl wait --for=create` errors | kubectl older than 1.31. Use Docker Desktop's kubectl or upgrade. |
| Brokers stuck `Pending` | `oneReplicaPerNode` needs one worker per broker. Check `kubectl get nodes` in that region. |
| Brokers can't reach the other regions | Routes or DNS are stale after a rebuild or Docker restart. Run `./cfk-mrc-sandbox.sh wire`. |
| `KafkaTopic` in `ERROR` with `40002` | The CR sets `spec.replicas` and placement together. Remove `spec.replicas`. |
| `KafkaTopic` in `ERROR` with `50003` | Every replica of that topic is offline, as expected for the east-only topic while east is down. It recovers by itself. |
| `broker.rack` shows `0` or `1` | `rackAssignment` is missing from the Kafka CR. |
