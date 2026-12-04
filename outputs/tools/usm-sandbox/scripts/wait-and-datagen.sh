#!/usr/bin/env bash
set -euo pipefail
for i in $(seq 1 60); do curl -sf localhost:18083/connectors >/dev/null && break; sleep 3; done
curl -s -X PUT localhost:18083/connectors/datagen-orders/config -H 'Content-Type: application/json' \
 -d '{"connector.class":"io.confluent.kafka.connect.datagen.DatagenConnector","kafka.topic":"orders","quickstart":"orders","max.interval":500,"iterations":1000000,"tasks.max":"1"}' >/dev/null
echo "datagen-orders created"
