# CFK multi-region cluster: GitOps repo layout

GoodLabs Studio · Reference scaffold · 2026-11-25 · Dummy values, not deployable as is

## 1. Purpose and summary

This is a starting layout for one repo that manages a 2.5-DC Multi-Region Cluster on Confluent for Kubernetes (CFK). It splits the CRs by how many regions may apply them. Infrastructure CRs (`KRaftController`, `Kafka`, `KafkaRestClass`) go to every region, each with its own overlay. Cluster-scoped objects (`KafkaTopic`, `ConfluentRolebinding`) go to exactly one region: the owner.

The split exists because the regional CFK operators never coordinate. Each one sees only its own Kubernetes cluster. In the 2026-11-25 sandbox, the same topic CR applied in two regions with drift correction caused the two operators to overwrite each other 9 times in 3 minutes. Deleting a duplicate CR deleted the topic from the whole cluster. The runbook `outputs/runbooks/mrc/mrc-dr-recovery-rolling-restart-runbook.md` has the full test results.

## 2. Layout

```text
cfk-mrc-gitops/
  base/                      # identical in every region
    kraftcontroller.yaml     # shared clusterID + quorum voters; RF-change API and auto leader rebalance off
    kafka.yaml               # rack awareness, placement defaults, internal-topic RF
    rack-rbac.yaml           # service account that lets brokers read the node's region label
    kafkarestclass.yaml      # "default" REST class, so topic CRs work wherever ownership lands
    urp-gate-job.yaml        # PostSync hook: region sync fails while URPs or under-min-ISR partitions exist
  regions/
    east/  west/  central/   # namespace, broker-id-offset, broker count, KRaft dependency namespace
  cluster-objects/           # topics + role bindings: applied to the OWNER region only
  argocd/
    platform-appset.yaml     # one Application per region, RollingSync one region per step
    cluster-objects-app.yaml # single Application; the two OWNER lines pick the region
    argocd-cm-health.yaml    # health checks so RollingSync waits for CFK to report RUNNING
```

## 3. Rules the layout enforces

| Rule | Where | Why |
|---|---|---|
| `clusterID`, quorum voters and placement JSON are written once | `base/` | All regions are one cluster. A per-region value would split it. |
| `broker-id-offset` and the KRaft dependency are per region and never change | `regions/<region>/` | CFK treats both as immutable. The CRD rejects a changed `clusterID` (seen in validation). |
| Rack awareness is set explicitly | `base/kafka.yaml` | Without it, `broker.rack` is a pod ordinal and region placement matches nothing (tested). |
| Internal topics get placement and RF explicitly | `base/kafka.yaml` | CFK sizes them from each region's own broker count. `__consumer_offsets` came out at RF 1 (tested). |
| `auto.leader.rebalance.enable=false` on the controllers | `base/kraftcontroller.yaml` | In KRaft the controller runs the imbalance check. Set only on brokers, leaders still failed back within a minute of a region rejoining. Set on the controllers, they stayed put (tested). |
| Topic CRs carry placement and no `spec.replicas` | `cluster-objects/topics/` | Admin REST rejects both together. SBC won't change a placement topic's replica count anyway (tested). |
| Cluster objects are applied in one region | `argocd/cluster-objects-app.yaml` | Duplicates fight under drift correction, and deleting one deletes the topic (tested). |
| `prune: false` on cluster objects | `argocd/cluster-objects-app.yaml` | Removing a file from Git must not delete a production topic. |
| One region per sync step | `argocd/platform-appset.yaml` | Parallel regional rolls can drop partitions below min ISR (CFK docs). |

## 4. Moving topic ownership to another region

1. Confirm the old owner is unreachable, or scale its CFK operator to zero.
2. Change the two `OWNER` lines in `argocd/cluster-objects-app.yaml` to the surviving region and merge.
3. Sync. CFK adopts the existing topics: same topic ID, same data, configs set to what the CRs list (tested).
4. When the old owner returns, keep its operator at zero. Clear the finalizers on its stale `KafkaTopic` and `ConfluentRolebinding` CRs, delete the CRs, then scale the operator back up. The runbook has the commands.
5. Move ownership back only as a separate, deliberate change, using the same steps.

## 5. What's validated and what isn't

Validated on 2026-11-25 against the local sandbox (CFK 3.4.1 CRDs, CP 8.4.1):
- All three region overlays render with `kubectl kustomize`.
- All three pass `kubectl apply --dry-run=server`. The KRaft CR was validated in a fresh namespace, because the live sandbox controllers correctly refused a different `clusterID`.
- Kustomize rewrites the ClusterRoleBinding subject to each region's namespace.
- `cluster-objects/` passes a server dry-run in the owner namespace.
- The ArgoCD manifests parse as YAML. The CFK status values the health checks read (`phase: RUNNING`, `state: CREATED`/`ERROR`) match what the sandbox reported.

Not tested:
- ArgoCD itself was not installed.
- The RollingSync strategy, the health-check Lua and the URP gate job have not run.
- The role binding needs an RBAC-enabled cluster.

> **Recommendation for the platform team:** before using this layout for anything real, install ArgoCD with progressive syncs enabled on a staging MRC. Push a broker config change through `platform-appset.yaml`. To test: the regions sync one at a time, each waits for its URP gate, and `--under-min-isr-partitions` stays empty for the whole rollout. Then run section 4 forward and back. Pass condition: no topic config changes, no CR in `ERROR`, and only one region holding topic CRs at every step.

## 6. Values to replace

- `clusterID`: generate once with `kafka-storage random-uuid`.
- Broker counts, storage sizes and the region names in the placement JSON.
- The ArgoCD cluster names (`k8s-east` and so on) and `repoURL`.
- Quorum voter endpoints, if the regions use external access in place of flat pod networking.
- Topic names, partition counts and retention for your own streams.
- Authentication on the `KafkaRestClass` and the URP gate, for an RBAC or mTLS cluster.
