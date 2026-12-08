# Salesforce SObject Sink: POC Setup

**Goal:** Prove that records produced to a Kafka topic in Confluent Cloud land in a Salesforce object, using the fully managed **Salesforce SObject Sink** connector.
**Scope:** One Salesforce sandbox, one object, one topic, one connector. Console (UI) only. No production data, no automation.
**Time:** About 1 to 2 hours once the Salesforce values are in hand.

## POC success criteria

1. The connector reaches **Running**.
2. A test record produced to the topic appears in the Salesforce object.
3. A second record with the same external ID updates the existing row instead of creating a duplicate (upsert).
4. A deliberately bad record lands in the error topic, and the connector keeps running.

## POC choices (and what changes for production)

| Area | POC | Production |
|---|---|---|
| Salesforce org | **Sandbox** or Developer Edition | Production org |
| Auth | **Client Credentials** (no keystore to build) | **JWT Bearer** (key and certificate) |
| Kafka credentials | API key (or "My account") | Service account with scoped ACLs |
| Objects | 1 (for example `Account`, or a custom object) | Up to 5 per connector |
| Batching | Off (simpler to read results) | On, batch size 200 |
| Operation | Upsert on an external ID | Same |
| Deployment | Console | REST or Terraform |

Do not use the `PASSWORD` grant type. Salesforce retires that flow on 2027-02-20.

---

## Part 1: Salesforce admin tasks (about 20 minutes)

Do these in the **sandbox**.

1. **Integration user.** Create a dedicated user. Its profile or permission set needs:
   - **API Enabled**
   - Create and Edit on the POC object
   - Field-level security on every field you will write
2. **Allow connected apps.** *Setup → External Client App Settings → enable **Allow creation of connected apps**.* This setting is hidden by default in new orgs.
3. **Create the app.** *Setup → App Manager → New Connected App* (or an External Client App):
   - Enable OAuth settings and pick OAuth scopes. The Confluent docs don't list scopes for Client Credentials. Start with `api`, the scope the other flows require.
   - Select **Enable Client Credentials Flow**.
   - Save, then copy the **Consumer Key** and **Consumer Secret**.
4. **Set the Run As user.** *Setup → Manage Connected Apps* (a different screen from App Manager) *→ the app → Edit Policies → Client Credentials Flow → Run As* → choose the integration user. Without this, authentication fails with `invalid_grant`.
5. **External ID field.** *Setup → Object Manager → POC object → Fields & Relationships → New.* Create a text field such as `External_Id__c` and tick **External ID**. Ticking **Unique** is also sensible, but the connector docs don't require it. Grant the integration user field-level security on it.
6. **My Domain URL.** Note it, in the form `https://<mydomain>.my.salesforce.com`. The generic `login.salesforce.com` does not work for Client Credentials.
7. **API quota.** Free Developer Edition orgs have a capped number of API calls per 24 hours (per the Confluent connector limits page). That is fine for a POC with a handful of records.

## Part 2: Hand-back checklist

Send secrets through an approved secret-sharing channel only.

- [ ] My Domain URL (sandbox)
- [ ] Consumer Key
- [ ] Consumer Secret
- [ ] Object API name (for example `Account` or `MyObject__c`)
- [ ] External ID field API name (for example `External_Id__c`)
- [ ] Confirmation that the Run As user has API Enabled and create/edit access on the object

## Part 2b: Networking for a Dedicated cluster (egress)

**No egress endpoint is needed.** Salesforce is a public SaaS endpoint. Per Confluent's connector networking page, a fully managed connector on a PrivateLink, peering or Transit Gateway cluster can reach public endpoints without an egress access point, egress PrivateLink endpoint or DNS forwarding. Those are for private targets only. The docs never state this as a standalone guarantee, so treat it as likely and confirm it by launching the connector on the Dedicated cluster.

The connector is always the one that dials out, and it never needs inbound access. So the question is **what source IP Salesforce sees**, and **what the network team must allow outbound**. Both depend on the cluster's network type. A Connect node runs in the same VPC/VNet as the cluster.

**Which network type is the Dedicated cluster?**

| Cluster network type | Source IP Salesforce sees | Egress IP list in Console/API? | What you must do |
|---|---|---|---|
| **Public endpoint** | A shared set of Confluent public egress IPs for that cloud and region | **Yes** (Cluster → Networking → Egress IPs) | Allowlist those IPs in Salesforce if the org restricts by IP |
| **PrivateLink** | A dynamic public IP/CIDR from the cloud provider region of the cluster | **No** | No IP allowlist is possible. Relax IP restrictions on the app (below) |
| **VPC peering or Transit Gateway** | Same: a dynamic public IP/CIDR from the cloud provider region | **No** | Same as PrivateLink |

Two points follow from this table.
- With PrivateLink, peering or TGW, the connector's traffic to Salesforce goes out to the public internet from Confluent's side. It does **not** transit your network. Your firewall doesn't need an egress rule for it.
- Confluent's public egress IPs are shared across all Confluent customers in that cloud and region. They are also **not guaranteed static**. An IP allowlist built on them is a weak control, and a major upgrade can change them.

**Egress requirements to hand to the network and Salesforce teams**

| # | Requirement | Value |
|---|---|---|
| 1 | Destination host | The My Domain URL: `<mydomain>.my.salesforce.com` (for a sandbox, the sandbox My Domain, which has a different hostname) |
| 2 | Port and protocol | TCP 443 (HTTPS) |
| 3 | Direction | Outbound from Confluent Cloud only. No inbound rules |
| 4 | DNS | Public DNS. No DNS forwarding is needed, because the name is publicly resolvable |
| 5 | Source IPs | Public-endpoint cluster: the Confluent egress list (get it with `confluent network ip-address list`, or `GET https://api.confluent.cloud/networking/v1/ip-addresses?cloud=<AWS\|GCP\|AZURE>&region=<region>&application=CONNECT&address-type=EGRESS`). Private cluster: none are published |
| 6 | Salesforce-side IP policy | If the Salesforce org or profile restricts login IPs, set the connected app's **IP Relaxation** to **Relax IP restrictions** (*Manage Connected Apps → app → Edit Policies*). On a public-endpoint cluster, you can add the Confluent egress IPs to the profile's Login IP Ranges or the org's Trusted IP Ranges instead |

Items 1, 2 and 6 come from general Salesforce behaviour, not from the Confluent connector page. The Confluent docs don't state the exact hostnames or ports. Confirm them on the first run.

**Recommendation.** Use FQDN-based egress rules (item 1), not IP ranges. Salesforce's own IP ranges are large and change. For the Salesforce side, prefer relaxed IP restrictions plus a tightly scoped integration user over an IP allowlist that can silently break.

**Other points for a Dedicated cluster**
- **Egress Private Link to Salesforce:** the Confluent compatibility table marks Salesforce as supported for AWS, Azure and Google Cloud PrivateLink, but it links to no setup guide. Salesforce's endpoints are public, so don't plan on a private path. Ask Confluent what that table entry covers before relying on it. Egress PrivateLink adds a premium of $0.03 per task per hour.
- **Public IP list not shown:** this is expected on a privately networked cluster. It is not a fault.
- **Unexpected source IPs in Salesforce logs:** Confluent says addresses outside the published list (for example `35.160.220.191` and `52.38.2.235`) are used only for an initial validation attempt. No data is sent from them, and they do not need allowlisting.
- **Failure signature:** an allowlist mismatch shows up after launch (synchronous validation is off), typically as `connection.host: Unable to connect to the server`, or as `invalid_grant` or `INVALID_LOGIN` style errors from Salesforce when it rejects the source IP.

**Add to the hand-back checklist (Part 2)**
- [ ] Cluster network type (public, PrivateLink, peering or TGW) and cloud/region
- [ ] Whether the Salesforce org restricts login or API access by IP
- [ ] Whether the app's IP Relaxation is set to **Relax IP restrictions**

## Part 3: Confluent Cloud console (OrgAdmin, about 20 minutes)

**Before you start**
- Create a topic, for example `sf-poc-account`.
- Make sure Schema Registry is enabled. The POC topic should use **Avro** (or JSON Schema or Protobuf).
- Register a schema whose fields match the Salesforce field API names.
- **Include a string field named `Id`, and always populate it.** With the custom ID field turned on, the connector copies the record's `Id` value into the external ID field (for example `External_Id__c`). If `Id` is missing or empty, the connector fails with `Id field is blank`. Don't also add `External_Id__c` to the schema.

**Build the connector.** Field labels below are the ones the Console shows for this connector. The config property behind each is in brackets.

1. **Connectors → + Add connector →** click the **Salesforce SObject Sink** card.
2. **Topic selection:** select `sf-poc-account` [`topics`].
3. **Kafka access → Kafka Cluster credentials:** choose **My account** or **Use an existing API key**. This is acceptable for a POC and is not recommended for production. Click **Continue**.
4. **Authentication:**
   - **Salesforce grant type:** `CLIENT_CREDENTIALS` [`salesforce.grant.type`]. The default is `PASSWORD`, so change it.
   - **Salesforce instance:** your My Domain URL [`salesforce.instance`]. The default `https://login.salesforce.com` does not work for this grant type.
   - **Salesforce consumer key** and **Salesforce consumer secret** [`salesforce.consumer.key`, `salesforce.consumer.secret`].
   - Leave username, password, password token and the JWT fields empty. They are not used for Client Credentials.
   - Click **Continue**.
5. **Configuration:**
   - **Input Kafka record value format:** `AVRO` [`input.data.format`].
   - **Number of salesforce objects:** `1` [`salesforce.object.num`].
   - **Batching configurations → Enable Batching:** off [`salesforce.enable.batching`].
   - **Object 1 configuration:**

     | Console label | Value | Property |
     |---|---|---|
     | Salesforce SObject1 Name | the object API name, for example `Account` | `salesforce.object1` |
     | Salesforce SObject1 Topics | `sf-poc-account` | `salesforce.object1.topics` |
     | Salesforce SObject1 Override | on | `salesforce.object1.override.event.type` |
     | Salesforce SObject1 Override Operation | `upsert` | `salesforce.object1.sink.operation` |
     | Salesforce SObject1 Use Custom Field | on | `salesforce.object1.use.custom.id.field` |
     | Salesforce SObject1 Custom Field Name | `External_Id__c` | `salesforce.object1.custom.id.field.name` |

   - Override must be **on**. The override operation only takes effect when it is, and it also removes the need for an `_EventType` field on each record.
   - Leave **Show other configurations** at defaults. Note that **Behavior on null record** defaults to `fail`, so a tombstone (null-value record) stops the task. Change it to `ignore` if your test topic may contain tombstones.
   - Click **Continue**.
6. **Sizing:** 1 task [`tasks.max`]. Click **Continue**.
7. **Review and Launch → Launch.** Status goes from *Provisioning* to *Running*.

**Equivalent connector config (reference only, for the later REST step)**

```json
{
  "connector.class": "SalesforceSObjectSink",
  "name": "SalesforceSObjectSinkConnector_poc",
  "kafka.auth.mode": "KAFKA_API_KEY",
  "kafka.api.key": "<kafka-api-key>",
  "kafka.api.secret": "<kafka-api-secret>",
  "topics": "sf-poc-account",
  "input.data.format": "AVRO",
  "salesforce.grant.type": "CLIENT_CREDENTIALS",
  "salesforce.instance": "https://<mydomain>.my.salesforce.com",
  "salesforce.consumer.key": "<consumer-key>",
  "salesforce.consumer.secret": "<consumer-secret>",
  "salesforce.enable.batching": "false",
  "salesforce.object.num": "1",
  "salesforce.object1": "Account",
  "salesforce.object1.topics": "sf-poc-account",
  "salesforce.object1.override.event.type": "true",
  "salesforce.object1.sink.operation": "upsert",
  "salesforce.object1.use.custom.id.field": "true",
  "salesforce.object1.custom.id.field.name": "External_Id__c",
  "tasks.max": "1"
}
```

## How this connector behaves (what to expect during the POC)

- **API used:** the Salesforce REST API. With batching on, it uses the Collections API (up to 200 records per call). With batching off, it makes one call per record.
- **Delivery:** at-least-once. Duplicates are possible, which is why the POC uses upsert on an external ID.
- **Operations:** insert, update, upsert and delete. By default the operation comes from each record's `_EventType` field (`created`, `updated`, `deleted`). Override replaces that with a fixed operation.
- **Topics it creates:** a success topic, an error topic and a dead letter queue, named `success-<id>`, `error-<id>` and `dlq-<id>` (`<id>` is the connector's logical ID, such as `lcc-xxxxx`).
- **Read-only fields:** fields Salesforce marks as not creatable or updatable are dropped from the write instead of failing the record.
- **Supported Salesforce API version:** up to 65.0.
- **Not supported:** polymorphic fields. A connector instance handles up to 5 objects.

## Part 4: Run the POC

| Step | Action | Expected result |
|---|---|---|
| 1 | Produce a record with `Id = "poc-001"` and a name of "POC One" (console producer, or the topic's message-producer UI) | New row in Salesforce, with `External_Id__c = poc-001` |
| 2 | Produce another record with `Id = "poc-001"` and a name of "POC One Updated" | The same row is updated, with no duplicate |
| 3 | Produce a record missing a required Salesforce field, or one that Salesforce validation rejects | Salesforce-side failures show in the **error topic** (and the DLQ). The connector stays Running, because `behavior.on.api.errors` defaults to `ignore`. |
| 4 | Check the `success-lcc-*` and `error-lcc-*` topics | Success and error records visible |

**Where to look when something fails:** the connector's **Logs** tab in the Console, then the error topic, then the DLQ. The error topic carries the Salesforce error response (API, validation and field-level errors).

**Capture for the POC readout:** screenshots of the Running connector, the Salesforce row before and after the update, and the error-topic record.

## Common POC failures

| Symptom | Fix |
|---|---|
| `invalid_grant` | Run As user not set (step 4 in Part 1), or the instance URL is `login.salesforce.com` instead of My Domain. |
| `400 Bad Request` | Client Credentials Flow not enabled on the app. |
| `invalid_client` | Wrong consumer key or secret. Check for trailing spaces. |
| `invalid_app_access` | The user's profile isn't approved on the app. Add it under Manage Connected Apps. |
| `Job creation failed` | The integration user lacks API Enabled or object permissions. |
| `Id field is blank` | Custom ID field is on but the record has no `Id` value. Populate `Id`, or turn the custom ID field off. |
| Records in the error topic or DLQ | Field names don't match the Salesforce API names, required fields are missing, or Salesforce validation or duplicate rules rejected the record. |
| A field is silently not written | Read-only fields (`CreatedDate`, formula, roll-up, auto-number and similar) are excluded by design and not configurable. |
| `_EventType field is missing` | Override isn't on. Turn it on and set the operation. |

## Out of scope for the POC (production follow-ups)

- JWT Bearer auth and certificate rotation
- Service account with scoped ACLs and RBAC
- Batching, task tuning and Salesforce API-quota sizing
- Multiple objects and relationship (lookup) fields
- Egress PrivateLink or other private egress paths (see Part 2b)
- REST or Terraform deployment

The full production-oriented version is in `salesforce-sobject-sink-salesforce-and-ui-setup.md` in this folder.

---

## Verification notes

- Checked against the Confluent docs on 2026-10-20: the SObject Sink page, its limits entry, the service-account page and the Connect API page. Not tested on a live cluster, because the `mcp-confluent` server was down.
- Client Credentials is used because it avoids building a keystore for a POC. The docs require the My Domain URL and a Run As user. The docs' own relationship sample uses `login.salesforce.com` with `CLIENT_CREDENTIALS`, which contradicts their repeated statement that the generic URL doesn't work. Stay with My Domain.
- Property names: the FAQ prose uses un-numbered shorthand (`salesforce.sink.object.operation`, `salesforce.use.custom.id.field`). Every JSON example, and the config reference, uses the numbered form (`salesforce.object1.sink.operation`, `salesforce.object1.use.custom.id.field`). The numbered form is the one to use.
- Upsert needs an `Id` field in the record. The connector copies that value into the external ID field. This is stated in the docs FAQ and is easy to miss.
- Not covered by the docs: which OAuth scopes Client Credentials needs, and whether `success-lcc` and `error-lcc` topics need extra ACLs under a service account. The docs list those ACLs for the Platform Event Sink only. Verify both on first run.
- Networking (Part 2b) is from the Confluent connector networking and public-egress-IP pages, read 2026-10-20. The hostname, port and IP Relaxation rows (items 1, 2 and 6) are general Salesforce behaviour and are not stated in the Confluent docs. Verify them on the first run. The Salesforce row in the PrivateLink compatibility table has no setup guide, so its meaning is unconfirmed. "No egress endpoint needed" is my reading of the public-connectivity table (peering, TGW and PrivateLink clusters can reach public endpoints), not an explicit docs statement. Confirm by launching the connector with no egress endpoint, or ask Confluent support to confirm in writing.
- A test record's schema must match the Salesforce field API names. This is the most likely POC stumbling block.
