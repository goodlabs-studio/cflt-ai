# Salesforce SObject Sink Connector: Salesforce-Side and UI Setup

**Connector:** Salesforce SObject Sink (fully managed, Confluent Cloud). Plugin class `SalesforceSObjectSink`.
**Purpose:** Writes records from Kafka topics into Salesforce objects (insert, update, upsert, delete) through the Salesforce REST/Collections API.
**Audience:** The Salesforce admin (Part 1), plus the Confluent Cloud OrgAdmin who builds the connector (Part 3).
**Source:** Confluent Cloud docs, Salesforce SObject Sink connector page (docs.confluent.io), checked 2026-10-20.

> Salesforce is retiring the username-password OAuth flow (`PASSWORD` grant type). Enforcement starts **2027-02-20**. Do not build on it. This document covers only the supported flows.

---

## 0. Decisions needed before starting

| # | Decision | Recommendation |
|---|---|---|
| 1 | Auth method | **JWT Bearer** for production. **Client Credentials** is simpler but needs a Run As user and your My Domain URL. |
| 2 | Target Salesforce object(s) | Up to 5 per connector. Each Kafka topic maps to exactly one object. |
| 3 | Write operation | `insert`, `update`, `upsert` or `delete`. **Upsert** is recommended, because delivery is at-least-once and upsert with an external ID is idempotent. |
| 4 | External ID field (if upsert) | An existing or new **External ID** field on the target object, for example `External_Id__c`. |
| 5 | Sandbox first? | Yes. Build and test in a sandbox. Sandbox login URLs differ from production. |

---

## Part 1: What the Salesforce admin does

### 1.1 Integration user

1. Create a **dedicated integration user**. Do not use a person's account.
2. Give the user a profile or permission set that includes:
   - **API Enabled**
   - Create, Read, Edit, and Delete (as needed) on each target object
   - **Field-level security** for every field the connector will write
3. Use one Salesforce user per connector if you may ever use the browser-authorized flow (see Appendix B).

### 1.2 Enable app creation (new orgs)

*Setup → External Client App Settings → enable **Allow creation of connected apps**.*
This setting is hidden by default in new orgs. Salesforce now steers new apps toward External Client Apps (ECA). Existing connected apps still work. The connector supports both.

### 1.3 Path A: JWT Bearer (recommended)

**Step 1: Generate a key and certificate** (done by the Salesforce admin, or by the integration team on a secure workstation):

```bash
openssl req -newkey rsa:2048 -nodes -keyout private.key -x509 -days 3650 -out public.crt
openssl pkcs12 -export -in public.crt -inkey private.key -out keystore.p12 -name salesforce-cert
keytool -importkeystore -srckeystore keystore.p12 -srcstoretype pkcs12 \
  -destkeystore salesforce.jks -deststoretype JKS
```

- `public.crt` is uploaded to Salesforce.
- `salesforce.jks` is uploaded to the connector. The connector **cannot read raw PEM**.
- The export password you choose at the `pkcs12 -export` prompt becomes the **keystore password**.
- A 10-year certificate avoids frequent rotation. Record the expiry date anyway.

**Step 2: Configure the Salesforce app.** *Setup → App Manager → edit the app (or create a new connected app / ECA):*
1. Under **API (Enable OAuth Settings)**, enable OAuth.
2. Select **Use digital signatures** and upload `public.crt`.
3. Select the OAuth scopes: `api`, `refresh_token` (and `offline_access`).

**Step 3: Pre-authorize the user.** *Setup → Manage Connected Apps → the app → Edit Policies:*
1. Set **Permitted Users** to **Admin approved users are pre-authorized**. JWT is non-interactive and cannot show a consent screen.
2. Under **Profiles** (or **Permission Sets**), add the integration user's profile.

**Step 4: Collect the values** listed in Part 2.

### 1.4 Path B: Client Credentials

1. *Setup → App Manager → edit the app → API (Enable OAuth Settings):* select **Enable Client Credentials Flow**, then save. This is often off by default on older apps.
2. *Setup → Manage Connected Apps* (a different screen from App Manager) *→ the app → Edit Policies → Client Credentials Flow → **Run As*** → select the integration user.
3. The Run As user needs **API Enabled** and access to the target objects.
4. **Use your My Domain URL** as the instance. `https://login.salesforce.com` does not work for this flow.
5. Collect the values listed in Part 2.

### 1.5 External ID field (upsert only)

1. *Setup → Object Manager → target object → Fields & Relationships → New.*
2. Create a field, for example `External_Id__c`, and tick **External ID** (and **Unique** if keys must not repeat).
3. Grant the integration user field-level security on it.
4. Send us the **API name**, including the `__c` suffix.
5. **Record shape:** with the custom ID field turned on, the connector copies each Kafka record's `Id` value into this external ID field. Every record must therefore carry a non-empty `Id`, or the connector fails with `Id field is blank`. Do not also include the external ID field itself in the record schema.

### 1.6 Relationship (lookup) fields (only if used)

- The parent object must have an **External ID** or indexed field.
- The Kafka record then references the parent by that external ID through the `__r` relationship field.
- Do not send both the lookup field (`__c`) and the relationship reference (`__r`) in the same record. Salesforce rejects that.

### 1.7 API capacity check

- Most editions allow about **15,000 API calls per 24 hours** (the Confluent docs cite this default).
- Without batching, the connector makes one call per record.
- With batching it sends up to 200 records per call.
- Review expected message volume against the org's limit. Monitor under *Setup → System Overview → API Usage*.

---

## Part 2: What to send back to us

Send secrets only through an approved secret-sharing channel, never by email or chat.

| Item | Path A (JWT) | Path B (Client Credentials) | Notes |
|---|---|---|---|
| My Domain URL | Yes | **Required** | `https://<mydomain>.my.salesforce.com`. Sandbox domains differ. |
| Consumer Key (client ID) | Yes | Yes | From the app. |
| Consumer Secret | No | Yes | From the app. |
| Integration username | Yes | No (Run As is set in Salesforce) | The JWT subject. Must be in the pre-authorized profile. |
| `salesforce.jks` keystore file | Yes | No | Binary file. |
| Keystore password | Yes | No | |
| Target object API name(s) | Yes | Yes | For example `Account`, or `MyObject__c`. |
| External ID field API name | If upsert | If upsert | For example `External_Id__c`. |
| Certificate expiry date | Yes | n/a | For our renewal calendar. |
| Sandbox or production | Yes | Yes | |

---

## Part 3: Building the connector in the Confluent Cloud UI (OrgAdmin)

**Prerequisites**
- A Kafka cluster with the source topic already created.
- Schema Registry enabled. The topic value must be Avro, JSON Schema or Protobuf.
- Private networking set up beforehand, if required. For a Dedicated cluster, the egress requirements (destination host, port 443, source IPs by network type, Salesforce IP Relaxation) are in Part 2b of `salesforce-sobject-sink-POC.md` in this folder.

**Steps**
1. Go to the environment, then the cluster, then **Connectors → + Add connector → Salesforce SObject Sink**.
2. **Topics:** select the topic(s) that feed Salesforce.
3. **Kafka access:** choose **Service account** (recommended for production).
   - Click **Create a new one** and name it.
   - Click **Add all required ACLs…**. These are READ on the topic, CREATE and WRITE on the `dlq-lcc-` prefix, and READ on the `connect-lcc-` consumer group prefix.
   - The creator must hold the **Assigner** role on the service account. OrgAdmin has this.
4. **Authentication:**
   - **Salesforce grant type:** `JWT_BEARER` or `CLIENT_CREDENTIALS`. Never `PASSWORD`.
   - **Salesforce instance:** the My Domain URL.
   - JWT: enter the username and consumer key, upload `salesforce.jks`, and enter the keystore password.
   - Client Credentials: enter the consumer key and consumer secret.
5. **Configuration:**
   - **Input Kafka record value format:** `AVRO`, `JSON_SR` or `PROTOBUF`.
   - **Number of Salesforce objects:** 1 to 5.
   - **Batching:** enable it, with batch size 200 (the maximum). Leave **All Or None** off unless the whole batch must fail together.
   - **Object 1:**
     - **SObject name** and **topics**.
     - **Override:** turn it on if records do not carry an `_EventType` field. Then pick the operation (`insert`, `update`, `upsert` or `delete`).
     - **Use custom field:** turn it on for upsert, and enter the External ID field name.
   - **Other configurations → Behavior on null record:** `fail` (the default), `ignore` or `delete`. This decides how tombstones are handled.
   - **Ignore null fields:** `false` (the default) clears fields that arrive as null. Set `true` to leave existing values untouched.
6. **Sizing:** accept the recommended task count, or set your own.
7. **Review and Launch.** Status moves from *Provisioning* to *Running*.

**Behaviour to know about**
- **Delivery:** at-least-once.
- **Auto-created topics:** the connector creates a success topic, an error topic and a dead letter queue (DLQ) topic, each suffixed with the connector ID.
- **Error handling:** malformed records go to the error topic and the connector keeps running. Monitor that topic.
- **API errors:** `behavior.on.api.errors` defaults to `ignore`.
- **`_EventType`:** records need it (`created`, `updated`, `deleted`) unless you turn on Override. The connector is designed around output from the Salesforce PushTopic Source connector, which adds this field automatically.

---

## Part 4: Verification

1. Produce a test record to the topic.
2. In Salesforce, confirm the record exists, or that the upsert matched the expected external ID.
3. Check the connector's success and error topics in Confluent Cloud.
4. Check *Setup → System Overview → API Usage* to confirm calls are being batched.

---

## Troubleshooting

| Error | Likely cause | Fix |
|---|---|---|
| `invalid_grant` (Client Credentials) | No Run As user, or wrong instance URL | Set Run As in Manage Connected Apps. Use the My Domain URL. |
| `invalid_grant` (JWT) | Certificate expired or mismatched, user not pre-authorized, or audience mismatch | Re-upload the cert. Pre-authorize the profile. Set the instance to the My Domain URL. |
| `invalid_app_access` | User's profile not approved on the app | Add the profile under Manage Connected Apps. |
| `invalid_client` | Wrong consumer key or secret | Re-copy them, and check for trailing spaces. |
| `400 Bad Request` (Client Credentials) | Client Credentials Flow not enabled on the app | Enable it in App Manager. |
| `Job creation failed` | Integration user lacks permissions | Grant API Enabled and CRUD on the object. |
| `_EventType field is missing` | Records lack `_EventType` and Override is off | Add the field, or turn on Override and set the operation. |
| `Connection refused` | Firewall or private-networking block | Check the network path to Salesforce. |
| Lag, or API limit errors | No batching, or too few tasks | Enable batching and raise the task count. |

---

## Appendix A: Why not `PASSWORD`

Salesforce is retiring the username-password OAuth flow. Orgs created in Summer '26 or later already cannot use it. Enforcement for existing orgs starts 2027-02-20. A connector still on `PASSWORD` will stop authenticating on that date.

## Appendix B: Browser-authorized flow (`OAUTH2_AUTH_CODE_BYOA`)

Supported, but it needs a one-time manual **Connect with Salesforce** browser authorization, so it does not fit a REST pipeline.
- Callback URL on the Salesforce app: `https://confluent.cloud/api/connect/oauth/callback`.
- Disable PKCE and refresh-token rotation. Set the refresh token policy to *Valid Until Revoked*.
- Salesforce allows only **5 OAuth approvals per user per app**. Use a separate user for each connector.

---

## Verification notes

- The `mcp-confluent` server was down when this was written, so nothing here was validated against a live cluster.
- Property names: the FAQ prose uses un-numbered shorthand, while the config reference and every JSON example use the numbered form (`salesforce.object1.sink.operation`). Use the numbered form. This was checked against the docs on 2026-10-20.
- Upsert with the custom ID field requires an `Id` value in every record (docs FAQ). It is now in section 1.5.
- The extra `success-lcc` and `error-lcc` ACLs are documented for the Platform Event Sink only. For the SObject Sink they are my inference, so verify them on first deploy.
