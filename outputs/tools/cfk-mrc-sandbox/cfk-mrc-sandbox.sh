#!/usr/bin/env bash
# Local 3-region CFK Multi-Region Cluster sandbox on kind (2.5-DC: east + west full, central tiebreaker).
# Everything runs on localhost Docker. Never point this at a real or client cluster.
#
#   ./cfk-mrc-sandbox.sh up                 build all three regions and wait until healthy
#   ./cfk-mrc-sandbox.sh status             quorum, brokers/racks, topics
#   ./cfk-mrc-sandbox.sh topics [region]    apply sample-topics.yaml in the owner region (default east)
#   ./cfk-mrc-sandbox.sh kx <region> '<cmd>' run a Kafka CLI command in that region's kafka-0 ($B = bootstrap)
#   ./cfk-mrc-sandbox.sh pause-site <region>   simulate an outage (nodes frozen, etcd + disks kept)
#   ./cfk-mrc-sandbox.sh resume-site <region>
#   ./cfk-mrc-sandbox.sh kill-site <region>    simulate total loss (kind cluster deleted: etcd + PVs gone)
#   ./cfk-mrc-sandbox.sh rebuild-site <region> recreate a killed region from the same CRs
#   ./cfk-mrc-sandbox.sh down               delete all three clusters and the sandbox kubeconfig
#
# Use the sandbox kubeconfig for your own kubectl commands:
#   export KUBECONFIG=$(./cfk-mrc-sandbox.sh kubeconfig)
set -euo pipefail

SANDBOX_DIR=${CFK_MRC_SANDBOX_DIR:-$HOME/.cfk-mrc-sandbox}
CFK_CHART_VERSION=${CFK_CHART_VERSION:-0.2038.24}   # CFK 3.4.1
CP_VERSION=${CP_VERSION:-8.4.1}
INIT_VERSION=${INIT_VERSION:-3.4.1}
KIND_NODE_IMAGE=${KIND_NODE_IMAGE:-kindest/node:v1.33.1}
REGIONS="east west central"
HERE=$(cd "$(dirname "$0")" && pwd)

# A separate kubeconfig, so nothing here can touch your real contexts (EKS, OCP, ...).
export KUBECONFIG=$SANDBOX_DIR/kubeconfig
mkdir -p "$SANDBOX_DIR"

# Per-region values. idx drives non-overlapping CIDRs: pods 10.<i>0.0.0/16, services 10.1<i>0.0.0/16.
idx()  { case $1 in east) echo 1;; west) echo 2;; central) echo 3;; *) die "unknown region $1";; esac; }
kofs() { case $1 in east) echo 9990;; west) echo 9992;; central) echo 9994;; esac; }   # KRaft node IDs
bofs() { case $1 in east) echo 0;; west) echo 100;; central) echo 200;; esac; }        # broker ID offsets
brep() { case $1 in east|west) echo 2;; central) echo 1;; esac; }                      # brokers per region
ctx()  { echo "kind-mrc-$1"; }
die()  { echo "error: $*" >&2; exit 1; }
log()  { echo "[$(date +%T)] $*"; }
live() { kind get clusters 2>/dev/null | grep -qx "mrc-$1"; }
k()    { local r=$1; shift; kubectl --context "$(ctx "$r")" -n "$r" "$@"; }
nodeip() { docker inspect -f '{{(index .NetworkSettings.Networks "kind").IPAddress}}' "$1"; }

PLACEMENT='{"version":2,"replicas":[{"count":2,"constraints":{"rack":"east"}},{"count":2,"constraints":{"rack":"west"}}],"observers":[{"count":1,"constraints":{"rack":"central"}}],"observerPromotionPolicy":"under-min-isr"}'

preflight() {
  local t; for t in docker kind kubectl helm; do command -v $t >/dev/null || die "$t not found (brew install $t)"; done
  docker info >/dev/null 2>&1 || die "Docker is not running"
  local mem; mem=$(docker info --format '{{.MemTotal}}'); [ "$mem" -ge 12000000000 ] || echo "warning: Docker has $((mem/1073741824)) GiB; the sandbox needs about 10 GiB"
  kubectl wait --help 2>/dev/null | grep -q -- '--for=create' || die "kubectl too old: need 1.31+ for 'wait --for=create'"
}

cluster_id() {
  # One KRaft cluster ID shared by all regions, generated once. The CRD requires exactly 22 chars.
  [ -s "$SANDBOX_DIR/cluster-id" ] || docker run --rm --entrypoint kafka-storage "confluentinc/cp-server:$CP_VERSION" random-uuid > "$SANDBOX_DIR/cluster-id"
  cat "$SANDBOX_DIR/cluster-id"
}

chart() {
  [ -d "$SANDBOX_DIR/confluent-for-kubernetes" ] && return
  helm repo add confluentinc https://packages.confluent.io/helm >/dev/null 2>&1 || true
  helm repo update confluentinc >/dev/null
  helm pull confluentinc/confluent-for-kubernetes --version "$CFK_CHART_VERSION" --untar --untardir "$SANDBOX_DIR"
}

create() {
  local r=$1 i n; i=$(idx "$r")
  live "$r" && { log "$r: cluster exists"; return; }
  { cat <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  podSubnet: "10.${i}0.0.0/16"
  serviceSubnet: "10.1${i}0.0.0/16"
nodes:
- role: control-plane
  labels: {topology.kubernetes.io/region: $r}
EOF
    # oneReplicaPerNode needs one worker node per broker.
    for n in $(seq 1 "$(brep "$r")"); do printf -- "- role: worker\n  labels: {topology.kubernetes.io/region: %s}\n" "$r"; done
  } > "$SANDBOX_DIR/kind-$r.yaml"
  log "$r: creating kind cluster"
  kind create cluster --name "mrc-$r" --image "$KIND_NODE_IMAGE" --config "$SANDBOX_DIR/kind-$r.yaml" --kubeconfig "$KUBECONFIG" >/dev/null
  kubectl --context "$(ctx "$r")" create ns "$r" >/dev/null
  # Expose CoreDNS on a fixed NodePort so the other regions can forward <region>.svc.cluster.local to it.
  kubectl --context "$(ctx "$r")" -n kube-system apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Service
metadata: {name: kube-dns-np}
spec:
  type: NodePort
  selector: {k8s-app: kube-dns}
  ports:
  - {name: dns, port: 53, targetPort: 53, protocol: UDP, nodePort: 30053}
  - {name: dns-tcp, port: 53, targetPort: 53, protocol: TCP, nodePort: 30053}
EOF
}

wire() {
  # Flat pod networking: every node routes every other region's per-node pod CIDR via that node.
  local r o n on cidr cf
  for r in $REGIONS; do live "$r" || continue
    for n in $(kind get nodes --name "mrc-$r"); do
      for o in $REGIONS; do [ "$o" = "$r" ] && continue; live "$o" || continue
        kubectl --context "$(ctx "$o")" get nodes -o jsonpath='{range .items[*]}{.metadata.name} {.spec.podCIDR}{"\n"}{end}' |
        while read -r on cidr; do docker exec "$n" ip route replace "$cidr" via "$(nodeip "$on")"; done
      done
    done
  done
  # Cross-cluster DNS: forward each other region's namespace zone to that region's CoreDNS NodePort.
  for r in $REGIONS; do live "$r" || continue
    cf=$(kubectl --context "$(ctx "$r")" -n kube-system get cm coredns -o jsonpath='{.data.Corefile}' |
         awk '/^[a-z]+\.svc\.cluster\.local:53 \{/{skip=1} !skip{print} skip&&/^\}/{skip=0}')
    for o in $REGIONS; do [ "$o" = "$r" ] && continue; live "$o" || continue
      cf+=$'\n'"$o.svc.cluster.local:53 {"$'\n'"    errors"$'\n'"    cache 5"$'\n'"    forward . $(nodeip "mrc-$o-control-plane"):30053"$'\n'"}"
    done
    printf '%s\n' "$cf" > "$SANDBOX_DIR/Corefile-$r"
    kubectl --context "$(ctx "$r")" -n kube-system create cm coredns --from-file=Corefile="$SANDBOX_DIR/Corefile-$r" --dry-run=client -o yaml |
      kubectl --context "$(ctx "$r")" apply -f - >/dev/null 2>&1
    kubectl --context "$(ctx "$r")" -n kube-system rollout restart deploy coredns >/dev/null
  done
  log "cross-region routes and DNS wired"
}

crs() {
  local r=$1 cid; cid=$(cluster_id)
  cat <<EOF
apiVersion: v1
kind: ServiceAccount
metadata: {name: kafka, namespace: $r}
---
# Rack awareness reads the node's region label: the broker service account needs get/list on nodes + pods.
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: kafka-rack-awareness}
rules:
- apiGroups: [""]
  resources: [nodes, pods]
  verbs: [get, list]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: kafka-rack-awareness}
subjects: [{kind: ServiceAccount, name: kafka, namespace: $r}]
roleRef: {kind: ClusterRole, name: kafka-rack-awareness, apiGroup: rbac.authorization.k8s.io}
---
apiVersion: platform.confluent.io/v1beta1
kind: KRaftController
metadata:
  name: kraftcontroller
  namespace: $r
  annotations: {platform.confluent.io/broker-id-offset: "$(kofs "$r")"}
spec:
  replicas: 1
  clusterID: $cid
  image: {application: "confluentinc/cp-server:$CP_VERSION", init: "confluentinc/confluent-init-container:$INIT_VERSION"}
  dataVolumeCapacity: 2Gi
  listeners: {advertisedListenersEnabled: true}
  controllerQuorumVoters:
    - {brokerEndpoint: kraftcontroller-0.kraftcontroller.east.svc.cluster.local:9074, nodeId: 9990}
    - {brokerEndpoint: kraftcontroller-0.kraftcontroller.west.svc.cluster.local:9074, nodeId: 9992}
    - {brokerEndpoint: kraftcontroller-0.kraftcontroller.central.svc.cluster.local:9074, nodeId: 9994}
  configOverrides:
    jvm: ["-Xms384m", "-Xmx384m"]
    server:
      # SBC runs on the controllers in KRaft; this flag only takes effect here. Off = CR spec.replicas never moves replicas.
      - confluent.balancer.replication.factor.change.enabled=${SBC_RF_CHANGE:-false}
      # In KRaft the controller runs the leader-imbalance check, so this must be set HERE.
      # Setting it on brokers only left the controllers at the default (true): leaders failed back anyway.
      - auto.leader.rebalance.enable=${AUTO_LEADER_REBALANCE:-false}
---
apiVersion: platform.confluent.io/v1beta1
kind: Kafka
metadata:
  name: kafka
  namespace: $r
  annotations: {platform.confluent.io/broker-id-offset: "$(bofs "$r")"}
spec:
  replicas: $(brep "$r")
  image: {application: "confluentinc/cp-server:$CP_VERSION", init: "confluentinc/confluent-init-container:$INIT_VERSION"}
  dataVolumeCapacity: 2Gi
  rackAssignment:
    nodeLabels: [topology.kubernetes.io/region]   # without this, broker.rack is a pod ordinal
  oneReplicaPerNode: true
  podTemplate: {serviceAccountName: kafka}
  dependencies:
    kRaftController:
      clusterRef: {name: kraftcontroller, namespace: $r}
  configOverrides:
    jvm: ["-Xms512m", "-Xmx512m"]
    server:
      - confluent.balancer.enable=true
      - min.insync.replicas=2
      - auto.leader.rebalance.enable=${AUTO_LEADER_REBALANCE:-false}
      - confluent.log.placement.constraints=$PLACEMENT
      - confluent.offsets.topic.placement.constraints=$PLACEMENT
      - confluent.transaction.state.log.placement.constraints=$PLACEMENT
      # CFK sizes these from each region's own broker count (RF 1 here without overrides).
      - default.replication.factor=4
      - offsets.topic.replication.factor=4
      - transaction.state.log.replication.factor=4
      - confluent.license.topic.replication.factor=3
      - confluent.metrics.reporter.topic.replicas=3
      - confluent.balancer.topic.replication.factor=3
---
# Topic CRs reconcile through this, wherever topic ownership lands.
apiVersion: platform.confluent.io/v1beta1
kind: KafkaRestClass
metadata: {name: default, namespace: $r}
spec:
  kafkaClusterRef: {name: kafka, namespace: $r}
EOF
}

cfk() {
  local r=$1 n img
  chart
  log "$r: pulling images on every node"
  # kind load fails on multi-arch images ("content digest not found"), so each node pulls directly.
  for n in $(kind get nodes --name "mrc-$r"); do
    ( for img in "cp-server:$CP_VERSION" "confluent-init-container:$INIT_VERSION" "confluent-operator:$CFK_CHART_VERSION"; do
        docker exec "$n" crictl pull "docker.io/confluentinc/$img" >/dev/null; done ) &
  done; wait
  log "$r: installing CFK $CFK_CHART_VERSION and applying CRs"
  helm --kube-context "$(ctx "$r")" upgrade --install confluent-operator "$SANDBOX_DIR/confluent-for-kubernetes" -n "$r" --set namespaced=true >/dev/null
  crs "$r" > "$SANDBOX_DIR/cp-$r.yaml"
  kubectl --context "$(ctx "$r")" apply -f "$SANDBOX_DIR/cp-$r.yaml" >/dev/null
}

wait_pod() { k "$1" wait --for=create "pod/$2" --timeout=900s >/dev/null && k "$1" wait --for=condition=Ready "pod/$2" --timeout=900s >/dev/null && log "$1/$2 ready"; }

wait_all() {
  local r p pids=""
  for r in $REGIONS; do live "$r" || continue
    wait_pod "$r" kraftcontroller-0 & pids+=" $!"
    for p in $(seq 0 $(( $(brep "$r") - 1 ))); do wait_pod "$r" "kafka-$p" & pids+=" $!"; done
  done
  for p in $pids; do wait "$p"; done
}

kx() { local r=$1; shift; k "$r" exec -i kafka-0 -c kafka -- bash -c "B=kafka.$r.svc.cluster.local:9071; $*"; }

any_live() { local r; for r in $REGIONS; do live "$r" && { echo "$r"; return; }; done; die "no region is up"; }

status() {
  local r; r=$(any_live)
  kx "$r" 'kafka-metadata-quorum --bootstrap-server $B describe --status 2>/dev/null | grep -E "LeaderId|CurrentVoters" | cut -c1-160
           echo; kafka-broker-api-versions --bootstrap-server $B 2>/dev/null | grep "^kafka" | sed "s/ -> .*//" | sort
           echo; kafka-topics --bootstrap-server $B --describe --exclude-internal 2>/dev/null | grep -E "Partition:" | grep -v "Topic: _" | cut -f2-8'
}

topics() {
  local r=${1:-east}
  sed "s/namespace: OWNER/namespace: $r/" "$HERE/sample-topics.yaml" | kubectl --context "$(ctx "$r")" apply -f -
  k "$r" wait --for=jsonpath='{.status.state}'=CREATED kafkatopic --all --timeout=180s
}

up() {
  preflight; cluster_id >/dev/null
  local r
  for r in $REGIONS; do create "$r" & done; wait
  wire
  chart   # fetch once: parallel helm untar into the same dir races and fails
  local pids="" p
  for r in $REGIONS; do cfk "$r" & pids+=" $!"; done
  for p in $pids; do wait "$p" || die "CFK install failed in one region; rerun '$0 up'"; done
  wait_all
  status
  log "up. export KUBECONFIG=$KUBECONFIG"
}

down() {
  local r; for r in $REGIONS; do live "$r" && kind delete cluster --name "mrc-$r" --kubeconfig "$KUBECONFIG" >/dev/null && log "$r deleted"; done
  rm -f "$KUBECONFIG"
}

pause_site()  { local n; for n in $(kind get nodes --name "mrc-$1"); do docker pause "$n" >/dev/null; done; log "$1 paused"; }
resume_site() { local n; for n in $(kind get nodes --name "mrc-$1"); do docker unpause "$n" >/dev/null; done; log "$1 resumed"; }
kill_site()   { kind delete cluster --name "mrc-$1" --kubeconfig "$KUBECONFIG" >/dev/null; log "$1 deleted (etcd, PVs and topic CRs gone)"; }
rebuild_site() {
  local r=$1; idx "$r" >/dev/null
  create "$r"; wire; cfk "$r"
  wait_pod "$r" kraftcontroller-0
  for p in $(seq 0 $(( $(brep "$r") - 1 ))); do wait_pod "$r" "kafka-$p"; done
  log "$r rebuilt from the same CRs. Topic CRs were NOT re-applied here (single-owner rule)."
}

cmd=${1:-}; shift || true
case $cmd in
  up) up ;;
  down) down ;;
  status) status ;;
  topics) topics "$@" ;;
  kx) kx "$@" ;;
  pause-site) pause_site "$1" ;;
  resume-site) resume_site "$1" ;;
  kill-site) kill_site "$1" ;;
  rebuild-site) rebuild_site "$1" ;;
  wire) wire ;;
  kubeconfig) echo "$KUBECONFIG" ;;
  *) sed -n '2,17p' "$0"; exit 1 ;;
esac
