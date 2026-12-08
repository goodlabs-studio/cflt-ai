**CONFLUENT STREAMHOUSE · LIGHTNING TABLES AND FLINK**

# Lightning Tables serve lookups and Flink does the processing: two engines on one topic

Sriram Kannan, GoodLabs Studio · v1.0 · 2026-11-25 · For field and pre-sales use

Lightning Tables and Confluent Cloud for Apache Flink are separate features with separate engines. They share Kafka topics, Schema Registry and RBAC, but neither one runs on the other, and Flink SQL can't query a Lightning Table. Position Lightning Tables for fast lookups by apps and agents, and Flink for joins, aggregation and analysis over history plus live data.

## 1. Purpose and summary

Customers hear "Streamhouse" and "SQL" and assume one engine answers every query. It doesn't, and a demo that implies it will set the wrong expectation. This note covers what each product does, how they connect, and what you can and can't claim.

| Section | Covers |
|---|---|
| 2 | Side-by-side comparison |
| 3 | How the two connect in a Streamhouse design |
| 4 | Unified history-plus-live queries from Flink, and what they cost |
| 5 | Choosing between a Lightning Table and Flink over JDBC |
| 6 | Single-engine alternatives and what they cost |
| 7 | Claims to make and claims to avoid |
| 8 | Open questions for Confluent |

Docs were checked on 2026-11-25. Sources are listed in section 9.

## 2. They are different products with different query engines

Streamhouse is Confluent's name for its existing stack (Kafka, connectors, Flink, Stream Governance) plus a new Query pillar. Flink sits in the Process pillar. Lightning Tables sit in the Query pillar alongside Tableflow and the Real-Time Context Engine (RTCE), which is the MCP interface over Lightning Tables [1][2].

| Criterion | Flink (Confluent Cloud for Apache Flink) | Lightning Tables |
|---|---|---|
| Streamhouse pillar | Process | Query |
| What it is | Stream and batch processing engine | Managed, read-only copy of one topic, built for fast lookups |
| Setup | Create a compute pool, submit statements | Enable it on a topic. No pool and no jobs to run |
| SQL dialect | Full Flink SQL: joins, aggregates, windows, DDL and DML, writes to topics | Read-only, one table per query. Filters, column selection, `ORDER BY`, `LIMIT`. No joins, aggregates, `GROUP BY` or subqueries [4] |
| What it reads | Kafka topics, plus Tableflow tables in snapshot mode [6] | Its own materialized copy of the topic, not the topic itself [3] |
| Freshness | Up to the current offsets | About 100 ms behind the topic [2] |
| Query latency | Seconds or more for a snapshot query. Streaming queries run continuously | 10–100 ms at 1,000+ QPS, per Confluent's launch test figures |
| Interfaces | SQL workspace, CLI, REST, Table API, JDBC | HTTP API, MCP (RTCE), JDBC, CLI, Console [3] |
| Billing | CFUs on the compute pool | Its own billing dimension |
| Availability | Multi-cloud | Confluent Cloud on AWS only [2] |

The two share one JDBC driver, and that causes confusion. The URL picks the engine: `jdbc:confluent:lightning://` goes to Lightning Tables, the Flink URL goes to Flink, and Flink-only properties such as `compute-pool-id` make a Lightning connection fail [5]. One client library doesn't mean one engine.

## 3. Flink shapes the data and Lightning Tables serve it

The two products work in sequence, and only in one direction. Lightning Tables can't join or aggregate, so that work has to happen in Flink first.

1. Source systems feed Kafka through managed connectors or CDC.
2. A Flink streaming job joins, enriches and aggregates, then writes a keyed, compacted output topic.
3. A Lightning Table on that output topic serves point and range lookups to apps, and RTCE serves the same data to AI agents over MCP.
4. Tableflow on the same topic serves Iceberg or Delta tables to the lakehouse or warehouse.

```mermaid
flowchart LR
  SRC[Source systems] --> K[(Kafka topic)]
  K --> F[Flink streaming job]
  F --> KO[(Keyed, compacted topic)]
  KO --> LT[Lightning Table]
  KO --> TF[Tableflow: Iceberg / Delta]
  LT --> APP[Apps via API / JDBC]
  LT --> AG[Agents via RTCE / MCP]
  TF --> LH[Lakehouse / warehouse]
```

*Figure 1. One governed topic, three serving paths. Flink reads topics; nothing reads back from a Lightning Table into Flink.*

On a compacted topic, the Lightning Table keeps the latest record per key and a tombstone deletes the key. On a topic with `cleanup.policy=delete` it keeps every record [2].

## 4. Flink queries history and live data together, but not at Lightning speed

Customers often ask for one query surface over "what's in the lake plus what just arrived". Flink snapshot queries already do this on a Tableflow-enabled topic. In hybrid mode, Flink reads the data Tableflow has already written to Iceberg or Delta, plus the newer tail still in Kafka, and returns one result [6]. The user doesn't need to know where the Tableflow flush boundary is.

```sql
-- Snapshot query over a Tableflow-enabled topic: Flink combines
-- the Tableflow table with the newer Kafka tail it hasn't written yet.
SET 'sql.snapshot.mode' = 'now';

SELECT account_id, SUM(amount) AS total_amount
FROM `payments.transaction.completed`
GROUP BY account_id;
```

This works with Confluent Managed Storage and with your own storage (BYOS). Reads are read-committed by default, so exactly-once producer output stays consistent across the Tableflow and Kafka parts [6]. Right after a compatible schema change, the Tableflow part can briefly show the older schema version.

What hybrid mode doesn't give you is Lightning's query latency. A snapshot query is a batch job on a compute pool, it takes seconds or more, and it competes with streaming jobs for CFUs. Freshness and latency are separate numbers, and the pitch should keep them apart.

| Need | Use | Why |
|---|---|---|
| Point lookups from many apps or agents | Lightning Table | 10–100 ms reads at high concurrency |
| Ad-hoc SQL over history plus live data | Flink snapshot query on a Tableflow topic | Full SQL, no need to know where the Tableflow flush boundary is |
| Continuous processing | Flink streaming query | Results update as events arrive |

> **Recommendation for the platform team:** run snapshot queries in a compute pool separate from production streaming jobs, so an analyst's query can't slow down a streaming job. To test: run a representative snapshot query during peak streaming load and confirm consumer lag on the streaming jobs stays within its alert threshold.

## 5. Pick by query shape and volume, not by the JDBC driver

Both products accept JDBC, so the driver doesn't decide anything. A Lightning Table query reads a table that's already built. A Flink query over JDBC starts a statement on a compute pool, and that statement shares CFUs with your streaming jobs.

| Criterion | Lightning Table over JDBC | Flink over JDBC |
|---|---|---|
| What one query does | Reads an already-built table | Starts a Flink statement on a compute pool |
| Latency | 10–100 ms (Confluent launch figure) | Seconds or more |
| Concurrency | 1,000+ QPS (Confluent launch figure) | Limited by pool CFUs, shared with streaming jobs |
| SQL | One table, filters, `ORDER BY`, `LIMIT` | Joins, aggregates, windows, history plus live |
| Capacity planning | None. Enable it per topic | Size and budget a compute pool |

The Lightning Table is the right choice when:

1. The lookup sits on a request path, such as "latest state for account X" inside an API call with a sub-second budget.
2. Many callers query at once: microservices, simple dashboards, or AI agents through RTCE.
3. The app needs current state by key from a compacted topic, the job a self-run Redis or key-value store would otherwise do.
4. Rows must stay queryable after topic retention removes them.
5. The team has no Flink skills and no compute pool to size.

Flink over JDBC is the right choice when:

1. The query needs a join, an aggregate or `GROUP BY`.
2. The query must cover history and live data together, through a snapshot query on a Tableflow-enabled topic.
3. Query volume is low, such as a few ad-hoc or scheduled queries an hour.
4. The answer must match the topic exactly.
5. The customer isn't on AWS.

When an app needs fast lookups of joined or aggregated data, use both. A Flink streaming job writes the result to a keyed, compacted topic, and the app queries the Lightning Table on that topic. Flink computes the result continuously, and each read is a lookup.

> **Recommendation for the account team:** the Flink figures in this section come from how snapshot queries run, not from a published latency or concurrency benchmark. To test: time a representative snapshot query on the customer's compute pool before quoting a number.

## 6. One engine can do both, but it adds a second governed copy of the data

Fast lookups and complex SQL push an engine in opposite directions. Serving thousands of lookups needs data pre-laid-out by key and near-zero work per query. Joins and aggregates need a planner, shuffles and memory for intermediate state. Flink is built for the second. Its feature for reading job state directly, Queryable State, has been deprecated since Flink 1.18 [10], and Confluent Cloud doesn't expose it, because Confluent Cloud Flink offers SQL and the Table API, not the DataStream API. Lightning Tables are built for the first.

Other products do both. The table below comes from general product knowledge, not from those vendors' docs, so check the details before quoting them to a customer.

| Category | Examples | How it does both | Cost |
|---|---|---|---|
| Streaming databases | RisingWave, Materialize | Keep SQL views with joins and aggregates updated as Kafka data arrives, and answer queries against them over the Postgres protocol | Another stateful system to run. Ad-hoc complex queries are slower than lookups |
| Real-time analytics databases | Apache Pinot, ClickHouse, StarRocks, Apache Druid | Load Kafka directly, index it, and answer filters and aggregates in milliseconds at high concurrency | Joins are limited or costly in some. Another copy of the data |
| Combined transactional and analytical databases | SingleStore, TiDB | Row and column storage in one database | Kafka becomes an input pipe, not the system of record |

Each of these keeps a second copy of the data, with its own access control, schemas and retention, outside Stream Governance. That's the separate-sink-per-consumer pattern Streamhouse is meant to remove. Confluent's design keeps two engines on one governed topic: Flink computes the result once, and the Lightning Table serves the reads. That's one copy of the logic, one governance layer, and no extra database to run.

When a single-engine vendor competes, the answer isn't that it can't be done:

1. **Their engine is another system to secure, audit and keep in sync.** For FSI customers that's another audit scope and another place erasure has to reach.
2. **Most production "fast complex SQL" is a fixed set of queries.** Flink computes them continuously and the Lightning Table serves them, and both are managed.
3. **Truly ad-hoc analytics goes to Flink snapshot queries or the lakehouse over Tableflow,** at seconds of latency.

The weak spot is a customer that needs ad-hoc aggregates in milliseconds for thousands of users, such as analytics shown to its own end users. Real-time analytics databases are built for that. Position Confluent as the governed feed into that database, through Tableflow or a connector, not as a replacement for it.

## 7. Claims to make and claims to avoid

| Claim | Status |
|---|---|
| "One governed topic feeds apps, agents and the lakehouse" | Supported. Lightning Tables, RTCE and Tableflow all read the same topic [1][2] |
| "Apps get sub-second lookups without running a database" | Supported. About 100 ms freshness, no consumers or jobs to run [2] |
| "Flink can query history and live data in one statement" | Supported, through snapshot queries on Tableflow-enabled topics [6] |
| "Flink SQL can query Lightning Tables" | Not documented as of 2026-11-25. Don't claim it |
| "Lightning Tables support joins and aggregates" | Not supported [4]. Do them upstream in Flink |
| "Lightning Tables and Flink always return the same answer" | Not supported. Confluent warns a Lightning Table query can return different results from a Flink query on the same topic [3] |
| "Available on Azure, GCP or Confluent Platform" | Not supported. Lightning Tables run on Confluent Cloud on AWS only [2] |

Two points matter for regulated customers. First, a Lightning Table keeps data after the topic's retention removes it, so `retention.ms` doesn't delete it from the serving layer. Erasure has to go through tombstones on a compacted topic. Second, API and JDBC access use Global API keys. MCP also accepts OAuth. In FSI, raise this early, because the canonical position is no long-lived shared secrets for service-to-service access.

## 8. Open questions

These are for the Confluent account team.

1. Is querying a Lightning Table from Flink SQL on the roadmap, and with what semantics?
2. Is OAuth or identity-pool authentication supported for the Lightning Tables HTTP API and JDBC paths?
3. When is Lightning Tables expected on Azure and GCP?
4. What ordering defines "most recent record" in upsert mode: offset order, or record timestamp?

## 9. Sources

1. Streamhouse explainer, Confluent Developer: https://developer.confluent.io/learn/streamhouse/
2. Lightning Tables overview: https://docs.confluent.io/cloud/current/lightning-tables/overview.html
3. Querying Lightning Tables: https://docs.confluent.io/cloud/current/lightning-tables/query/overview.html
4. Lightning Tables limitations: https://docs.confluent.io/cloud/current/lightning-tables/limitations.html
5. Lightning Tables JDBC: https://docs.confluent.io/cloud/current/lightning-tables/query/jdbc.html
6. Flink snapshot queries: https://docs.confluent.io/cloud/current/flink/concepts/snapshot-queries.html
7. Confluent Cloud for Apache Flink overview: https://docs.confluent.io/cloud/current/flink/overview.html
8. Tableflow overview: https://docs.confluent.io/cloud/current/topics/tableflow/overview.html
9. Real-Time Context Engine overview: https://docs.confluent.io/cloud/current/ai/real-time-context-engine/overview.html
10. Apache Flink 1.18 release notes (Queryable State deprecation, FLINK-32559): https://nightlies.apache.org/flink/flink-docs-release-2.0-preview1/release-notes/flink-1.18/
