#!/usr/bin/env bash
# Validation checklist. localhost only.
cd "$(dirname "$0")/.."; fail=0
ok(){ echo "PASS  $*"; }; bad(){ echo "FAIL  $*"; fail=1; }
for c in usm-controller usm-broker1 usm-broker2 usm-connect usm-agent; do
  [ "$(docker inspect -f '{{.State.Running}}' $c 2>/dev/null)" = true ] && ok "$c running" || bad "$c not running"; done
docker exec usm-broker1 kafka-topics --bootstrap-server localhost:9092 --list >/dev/null 2>&1 && ok "broker1 answers Admin API" || bad "broker1 Admin API"
for c in usm-controller usm-broker1 usm-broker2 usm-connect; do
  docker logs $c 2>&1 | grep -q "Creating http exporter named '_usm'" && ok "$c created _usm exporter" || bad "$c no _usm exporter line"
  n=$(docker logs $c 2>&1 | grep -c "isn't a known config.*usm"); [ "$n" = 0 ] && ok "$c no unknown-config for usm" || bad "$c unknown usm configs"; done
docker logs usm-controller 2>&1 | grep -q "No EventEmitter configured" && bad "controller: No EventEmitter configured" || ok "controller catalog EventEmitter configured"
curl -sf localhost:9910/stats/prometheus >/dev/null && ok "agent monitoring :9910 responds" || bad "agent :9910"
m=$(curl -s localhost:9910/stats/prometheus)
t=$(echo "$m" | awk '/^envoy_http_downstream_rq_total.*prefix="dataplane"/{print $2}'); [ "${t:-0}" -gt 0 ] && ok "dataplane received $t telemetry POSTs" || bad "no POSTs at dataplane"
echo "$m" | grep -E '^envoy_http_downstream_rq_xx.*dataplane' | grep -v ' 0$' | sed 's/^/INFO  /'
echo "INFO  expected: 5xx (NoHealthyUpstream) because ccloud host is the unresolvable .invalid placeholder"
docker logs usm-agent 2>&1 | grep 'POST /v1/' | tail -2 | sed 's/^/INFO  /'
[ "$(curl -s -m3 -o /dev/null -w '%{http_code}' localhost:9901/ 2>/dev/null)" = 000 ] && ok "agent admin 9901 not exposed on host" || bad "9901 exposed"
exit $fail
