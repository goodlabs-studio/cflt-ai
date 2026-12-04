# Choosing Between CDC and JDBC Source Connectors for Oracle, Db2 and PostgreSQL

**Audience:** application teams requesting a source connector into Confluent Cloud

---

When to pick CDC, and when not to, for Oracle, Db2 and PostgreSQL sources feeding Confluent Cloud.

## 1. The short version

**Start with the timing model.** CDC reads the transaction log, so changes reach Kafka within seconds: real-time, event-driven. JDBC polls on a schedule: batch and time-insensitive. Neither is safer by default. CDC costs more (DBA setup, log monitoring, heavier support, and higher Confluent Cloud usage cost), so choose it for a stated requirement from a named consumer or control owner. "Better," "best practice" and "might need it later" are not requirements.

**CDC** is warranted when at least one of these is a stated requirement:

1. **Real time:** delivery in seconds, because the consumer acts on each change.
2. **Deletes** must reach downstream.
3. **Every intermediate state** is needed (ledger entries, order lifecycle).
4. **Regulatory, audit or reconciliation** use, where a snapshot would not satisfy the control.
5. **Commit ordering** is required.
6. **Polling is unsafe:** no reliable timestamp or ID column, and a full reload is not acceptable. Try fixing the table first (for example, add `updated_at`).

Items 2 to 5 can apply to batch-timed workloads too. JDBC cannot deliver them regardless of timing.

**JDBC** is the right choice when all of these are true:

1. **Batch or time-insensitive:** minutes of latency is fine.
2. **Reference, current-state or periodic extract** data.
3. **No deletes**, or soft deletes you can see.
4. **Losing intermediate updates** between polls is acceptable.
5. **A reliable tracking column** exists, or the table is small enough for `bulk`.

Unsure? Run the decision tree in section 3. Connector choice by database is in section 5.

## 2. How each one works

| | JDBC source | CDC source |
|---|---|---|
| Timing | Batch or micro-batch. Latency is the poll interval plus query time | Real time. Typically seconds |
| Reads from | Tables, via SELECT | Transaction log (redo log, WAL, ASN capture tables) |
| Deletes | Never seen | Emitted as delete events |
| Multiple updates | Collapsed to the last one | Each one emitted |
| Ordering | By timestamp or ID column | By commit order |
| Cloud usage cost | Lower: current rows only, and a batch schedule cuts task hours and data | Typically higher: an event per change (often with before and after images), more throughput, always-on. Some CDC connectors are Premium-priced |
| Effort | Low: a read-only user | High: DBA setup, log or slot monitoring, single-task ceilings |
| Modes | `bulk`, `incrementing` (misses updates and deletes), `timestamp`, `timestamp+incrementing`, `query` | Snapshot, then streaming |
| Delivery | At-least-once | At-least-once (Postgres CDC V2: exactly-once in streaming mode) |

## 3. Decision tree: do I need CDC?

```
START: a request to move a database table into Kafka
  |
  v
Q1. Is this a REAL-TIME workload: must changes reach Kafka in SECONDS,
    or is the consumer event-driven (alerts, surveillance, fraud, real-time risk)?
    Batch and time-insensitive workloads answer NO.
      YES --> CDC.  Stop.
      NO
  |
  v
Q2. Does any consumer need to know when a row is DELETED?
    (hard deletes: purges, archival jobs, erasure requests, cache or index sync)
      YES --> CDC.  Stop.
      NO
  |
  v
Q3. Does any consumer need EVERY change to a row, not just its latest state?
    (ledger postings, order or trade state transitions, balance deltas)
      YES --> CDC.  Stop.
      NO
  |
  v
Q4. Does the feed support regulatory reporting, audit, or reconciliation
    where "we may have missed a change" is not an acceptable answer?
      YES --> CDC.  Stop.
      NO
  |
  v
Q5. Does any consumer depend on changes arriving in the same ORDER
    they were committed in the source database?
      YES --> CDC.  Stop.
      NO
  |
  v
Q6. Is polling UNSAFE for this table?
    Any of: no non-null, always-increasing timestamp or ID column;
    rows updated without touching that column; concurrent writers that
    can commit out of order; AND a full table reload is not acceptable.
      YES --> CDC.  Stop.
      NO
  |
  v
BATCH / TIME-INSENSITIVE: JDBC MEETS THE REQUIREMENTS.  Pick the mode:
    Small table, full refresh is fine ........ bulk
    Reliable tracking column .................. timestamp+incrementing
                                                (set timestamp.delay.interval.ms)
    Needs joins or filters in SQL ............. query mode
```

## 4. Real use cases in financial services

Generic industry patterns, not tied to any firm. "Q" refers to the decision tree questions.

### 4.1 JDBC meets the requirement (batch or time-insensitive)

| Scenario | Why polling is fine | Mode |
|---|---|---|
| **Security master, instrument reference** | Current value wanted, rare changes, deletes are inactive flags | `timestamp` or `bulk` |
| **Counterparty and legal entity reference** | Batch-updated reference system, current state is the need | `timestamp+incrementing` |
| **Calendars, FX fixings, day-count conventions** | Tiny tables, a full reload is cheap | `bulk` |
| **End-of-day P&L, positions, valuation extracts** | The business artifact is the EOD snapshot | `bulk` or `query` |
| **Nightly reconciliation inputs** | Reconciliation compares point-in-time copies | `bulk` or `timestamp+incrementing` |
| **Product catalog and fee schedules** | Planned release cadence, minutes of delay tolerated | `timestamp` |
| **BI and warehouse feeds** | Analytics use current state (if it feeds regulatory numbers, revisit Q4) | `timestamp+incrementing` or `query` |
| **Insert-only log tables** | No updates or deletes, so `incrementing` misses nothing (check the ID is monotonic) | `incrementing` |

### 4.2 CDC needed (real time, or change-level fidelity)

| Scenario | Why polling fails | Q |
|---|---|---|
| **Core ledger to fraud and AML monitoring** | Decisions in seconds. A 30-second poll lets a burst finish. Reversals edit rows in place | Q1, Q3 |
| **Order management to trade surveillance** | Supervisors must reconstruct the full lifecycle. A poll misses the amend before a cancel | Q3, Q4 |
| **Settlement status to break detection** | Pending to Failed to Pending between polls raises no alert | Q3, Q5 |
| **Payment hub to notification and liquidity** | Rejections and returns need immediate notice. Liquidity must match commit order | Q1, Q5 |
| **Positions and cash to risk and performance** | Consumers apply deltas. One collapsed update breaks the running balance | Q3, Q5 |
| **Customer master purges and erasure** | A purge is a DELETE. JDBC never sees it, so copies live on in downstream stores | Q2, Q4 |
| **Insurance claims and reserves** | Reserve history is audited. Changes reversed within one poll vanish | Q3, Q4 |
| **Regulatory reporting from transaction data** | Reviewers can ask for every change between two dates | Q4 |
| **Credit and trading limits cache** | A missed delete leaves a revoked limit live | Q1, Q2 |

### 4.3 Testing the request

**Often not CDC:**

- **"We need real time."** Is the consumer acting within seconds, or refreshing a dashboard every few minutes? (Q1)
- **"We need an audit trail."** Is an EOD snapshot or the source's own audit log enough? (Q4)
- **"It is a core system."** System importance is not a requirement.
- **"CDC is best practice."** Which of Q1 to Q6 applies?
- **"We might need history later."** See 4.4.

**Often CDC:**

- **"It is just a customer table."** If copies exist and erasure or retention rules apply, that is Q2.
- **"We only need the latest balance."** Until someone asks what it was at 14:02 (Q3, Q4).
- **"Our batch loads nightly."** A delete-and-reload makes a poll see updates but no deletes.
- **"We have an `updated_at` column."** Does every write path set it, including fixes and DBA scripts?

### 4.4 Planning for later

Moving from JDBC to CDC later means a new topic, a consumer cutover and a backfill. Weigh that one-time cost against CDC's recurring cost. If the requirement is committed and on the roadmap, decide now.

## 5. Database-specific guidance

### Connector availability

| Database | Approach | Connector | Availability | Docs |
|---|---|---|---|---|
| Oracle | CDC | Oracle XStream CDC Source (19c, 21c, Exadata) | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-oracle-xstream-cdc-source/cc-oracle-xstream-cdc-source.html> |
| Oracle | CDC | Oracle CDC Source, LogMiner (Premium) | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-oracle-cdc-source/cc-oracle-cdc-source.html> |
| Oracle | Non-CDC | Oracle Database Source (JDBC) | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-oracle-db-source.html> |
| PostgreSQL | CDC | PostgreSQL CDC Source V2 (Debezium) | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-postgresql-cdc-source-v2-debezium/cc-postgresql-cdc-source-v2-debezium.html> |
| PostgreSQL | Non-CDC | PostgreSQL Source (JDBC) | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-postgresql-source.html> |
| Db2 | CDC | Debezium Db2 (LUW; z/OS incubating) | **No fully managed option.** Self-managed on self-hosted Kafka Connect, or a partner CDC tool | <https://debezium.io/documentation/reference/stable/connectors/db2.html> |
| Db2 | Non-CDC | IBM Db2 Source (JDBC), LUW only | Fully managed, or self-managed on self-hosted Kafka Connect | <https://docs.confluent.io/cloud/current/connectors/cc-ibmdb2-source.html> |

Fully managed: Confluent runs the connector. Self-managed: your team runs Connect, the connector and the driver, and owns monitoring.

### 5.1 Oracle

- **XStream or LogMiner?** XStream for 19c or 21c where the DBA will enable GoldenGate replication and create an outbound server. LogMiner for older versions or when GoldenGate is off the table (Premium connector, more source load, DDL needs a DBA runbook).
- **One task.** XStream is capped at 1 task. Split table sets across connectors, each with its own outbound server.
- **`after.state.only`** is not an XStream property. Use the `ExtractNewRecordState` SMT or select columns in Flink.
- **Environment limits.** Capture cannot run on a Data Guard standby (ask about downstream capture). Autonomous is unsupported. RDS is 19c non-CDB only.
- **Tuning.** JDBC: set `numeric.mapping=best_fit` for NUMBER. XStream: plan undo retention for snapshots (ORA-01555) and set `heartbeat.interval.ms` on idle databases.

### 5.2 PostgreSQL

CDC V2 uses logical decoding (`pgoutput`), a replication slot and a publication. PostgreSQL 12 to 18, single task.

- **WAL growth** is the main risk. A slot holds WAL if the connector stops or during a long snapshot. Set `heartbeat.interval.ms`, monitor slot lag, never set `slot.drop.on.stop=true` in production.
- **`REPLICA IDENTITY FULL`** gives full before-images (needs DBA approval).
- **Publication and flags.** Pre-create a least-privilege publication. On RDS and Aurora, `rds.logical_replication=1` needs a reboot.
- **Failover and upgrades.** Before PG 17, slots do not follow a standby. Slots are lost in major upgrades, so follow the documented procedure. Avoid PG 17.5 (logical decoding bug).
- **Limits.** A primary key change means recreating the connector. RDS Proxy is unsupported. Generated columns are not emitted.

### 5.3 Db2

No fully managed Db2 CDC connector exists. The managed JDBC connector covers Db2 for LUW only.

| Platform | JDBC | CDC |
|---|---|---|
| Db2 LUW | Managed IBM Db2 Source | Self-managed Debezium Db2, or a partner tool |
| Db2 for z/OS | Not supported | Partner CDC, or MQ bridge |
| Db2 for i | Not supported | Partner CDC |

- **LUW reference data:** use managed JDBC. Test startup against production-sized data, since parallel SELECTs can hit log limits.
- **LUW CDC:** self-managed Debezium Db2 (ASN Capture). Needs an IBM InfoSphere Data Replication licence, a DBA for the capture agent, CD-table storage, the JDBC driver added by hand, and runs as a single task. Confirm the requirement is genuine, and confirm Confluent's support status for the connector.
- **z/OS:** partner CDC (IBM IIDR, Qlik Replicate, Precisely, tcVISION) or the MQ bridge using the managed IBM MQ Source Connector. Debezium z/OS support is incubating.
- **Debezium BOOLEAN columns** are captured in the snapshot only.

## 6. Operational considerations

- **Usage cost:** fully managed connectors are billed on connector tasks and data throughput, on top of Kafka cluster, storage and networking costs. CDC tends to cost more because every change is an event, high-churn tables multiply volume, and tasks run continuously. A JDBC `bulk` or `timestamp` poll on a schedule moves less data. Check current rates and the connector's pricing tier on the Confluent Cloud pricing page and Cost Estimator before committing to CDC.
- **Encryption:** decide on CSFLE for PII before the first message is produced.
- **Delivery:** JDBC and XStream are at-least-once. Postgres CDC V2 supports exactly-once in streaming mode for new connectors. Keep consumers idempotent.
- **Snapshots:** CDC snapshots the whole table by default. Schedule it and size undo or WAL.
- **Topics:** pre-create with the partition count you need (`<domain>.<entity>.<event>`).
- **Schema changes:** nullable adds are routine. Renames, type and primary key changes need a plan.
- **Throughput:** XStream, Postgres CDC V2 and Debezium Db2 are single-task. Split table sets across connectors.
- **Networking:** confirm the source is reachable from Confluent Cloud, and confirm PrivateLink or peering support for the specific connector.
- **Monitoring:** watch source-side lag (slot, redo or outbound server, capture agent), not just connector status.

## 7. Intake checklist

1. Database, version and platform (LUW, z/OS, i, RDS, on-prem)?
2. Tables, row counts, peak changes per second?
3. If CDC: which requirement, which named consumer or control owner, what breaks without it?
4. Required latency, and what does the consumer do within it?
5. Are deletes, intermediate states or ordering needed?
6. Does a reliable tracking column exist on every write path? Physical or soft deletes?
7. Is the source reachable from Confluent Cloud, or must Connect run in your network?
8. Has the DBA confirmed the prerequisites? Column data classification? Snapshot impact?

## TL;DR

- **Summary:** CDC reads the transaction log, so changes reach Kafka within seconds of commit, which makes it a real-time, event-driven pattern. JDBC polls on a schedule, so it fits batch and time-insensitive work.
- **Also check:** deletes, every intermediate change, commit ordering, or audit proof need CDC even when timing is relaxed.
- **Cost:** CDC adds DBA setup, log monitoring, single-task ceilings, a heavier support model and typically higher Confluent Cloud usage cost (more events, more throughput, some Premium-priced connectors). JDBC needs a read-only user.
- **Neither is safer by default.** Pick the one that matches a stated requirement. "Better," "best practice" and "might need it later" are not requirements.
- **Quick test:** the six questions in section 3.
- **Availability:** Oracle and PostgreSQL have fully managed CDC and JDBC connectors. Db2 has managed JDBC (LUW only). Db2 CDC is self-managed or partner.
