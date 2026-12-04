# USM sandbox (local, CP 8.1.6 + USM Agent 1.2.1)

Tags validated 2026-10-19 (arm64 native): `confluentinc/cp-server:8.1.6`, `confluentinc/cp-server-connect:8.1.6` (+ `kafka-connect-datagen:latest` from Confluent Hub at build), `confluentinc/cp-usm-agent:1.2.1`.
Topology: 1 KRaft controller + 2 brokers (RF2/ISR1, ~512 MB heap each) + Connect (datagen `orders`) + USM Agent. Everything bound to 127.0.0.1.

## What this proves / cannot prove
Proves: CP 8.1.6 accepts the `_usm` telemetry exporter and catalog-collector configs; brokers, controller and Connect POST `/v1/metrics` and `/v1/events` to the Agent dataplane (:10000); the Agent starts, renders its Envoy config, and serves `/stats/prometheus` on :9910; the Agent's route table / failure mode when Cloud is unreachable.
Cannot prove: registration in Confluent Cloud, metrics/lineage showing in the UI, Frontdoor/PrivateLink reachability, real API-key auth, mTLS/basic-auth to Cloud. `FRONTDOOR_URL` is a `.invalid` placeholder (RFC 2606; never resolves) and `render-agent-config.sh` refuses any other suffix.

## Run
```
make up        # renders .rendered/ from .env, starts stack, creates datagen connector
make validate  # checklist (scripts/validate.sh)
make logs / make agent-logs
make down      # docker compose down -v
```
`.env` is created from `.env.example` (placeholders only, git-ignored). Host ports: Kafka 29092/29093, Connect REST 18083 (not 8083, avoids clashes), Agent 9910/10000/9999. Agent admin 9901 is NOT published.

## How config actually works
- Agent image entrypoint `/usr/bin/usm-agent-start` (shell): runs `usm-agent-configgen /etc/confluent/usm-agent`, which renders Envoy YAML from `/etc/confluent/usm-agent/usm-agent.properties` (keys `confluent.usm-agent.*`: listener ports, dataplane basic-auth/ssl, `ccloud.host`, `ccloud.environment-id`, `ccloud.port`, `ccloud.basic.auth.credential.location`), then execs Envoy. Cloud credential = Envoy SDS secret `secrets/ccloud_credential.yaml` containing `Basic base64(key:secret)`; dataplane inbound creds in `secrets/cp_credential.yaml` (SHA1 htpasswd, default admin/admin, only if `dataplane.basic.auth.enabled=true`). Image default dir also holds `templates/`.
- Gotcha: `USM_AGENT_CUSTOM_ARGS` REPLACES all args (`set -- envoy $USM_AGENT_CUSTOM_ARGS`), so it takes Envoy flags (`-l trace`), not Agent config. If it contains `-c`, configgen is skipped entirely.
- Routes (from template): `/v1/events` -> Cloud `/mr/v1/events`; `/v1/metrics` -> `/tr/v1/metrics`; everything else 404. Controlplane: `/validz`, `/readyz`, `/healthz`.
- CP side: the cp image env mapping cannot express exporter name `_usm` (`____` renders `exporter-_usm`), so props live in `config/*.properties` and the compose `command` appends them to `/etc/kafka/kafka.properties` (or `kafka-connect.properties`) between `configure` and `launch`.
- Connect gotcha: the emitter keys are `confluent.connect.metadata.events.client.base.url` / `.api.key` / `.api.secret` (NO `emitter.` segment; only `emitter.type` has it). With the `emitter.` form, Connect fails with `no scheme was found for /v1/ev...`.
- Custom `command` skips mesos-setup, so Connect needs `CONNECT_REST_PORT=8083` set explicitly.

## Validation checklist (`make validate` automates 1-6)
1. All 5 containers running; Admin API answers.
2. Each CP log has `Creating http exporter named '_usm'`; no `isn't a known config` for usm keys.
3. Controller has no `No EventEmitter configured` (catalog collector wired).
4. `curl localhost:9910/stats/prometheus` responds.
5. `envoy_http_downstream_rq_total{...prefix="dataplane"}` > 0.
6. Admin 9901 unreachable from host.
7. Manual: `docker logs usm-agent | grep 'POST /v1'`; `curl localhost:18083/connectors/datagen-orders/status`.

## Expected failures (record, do not fix)
- Agent: every dataplane POST returns `503 NoHealthyUpstream` (access log), counted in `envoy_http_downstream_rq_xx{class="5"}`; `envoy_cluster_membership_total{envoy_cluster_name="ccloud"}=0` (strict-DNS cluster cannot resolve the placeholder). Agent emits no warning/error lines of its own at info level.
- CP: `Failed to send request POST http://usm-agent:10000/v1/{metrics,events} after 3 attempts ... 503`; Connect `Failed to publish connect event ... response code: 503`.
- Benign/unexplained: `Unable to submit events without credentials (HttpExporter)` appears on all nodes at startup even with api.key set; it also appeared before any events config on brokers, so it is not caused by this wiring.
