# Add a USM Agent to a cp-ansible-built CP cluster: one inventory change, one tagged playbook run

Date: 2026-12-03. Status: **not executed against a real cluster.** The playbook flow ran once in a local sandbox (cp-ansible 7.9.10, Agent 1.2.1, AlmaLinux 8 containers). Example inventory: `usm-cp-ansible-inventory-example.yml`.

Tags: **[D]** Confluent docs (checked 2026-12-03); **[T]** tested in the sandbox; **[I]** inferred; **[N]** not verified.

## 1. What this does and the rules it follows

cp-ansible installs the Agent on a new host in the `usm_agent` group, then re-renders and restarts every KRaft controller, broker and Connect worker so they send telemetry to it [D]. The Agent is deployed first, then the CP components in order, which avoids "connection refused" errors [D].

1. **Use the inventory and collection that built the cluster.** cp-ansible regenerates `server.properties` and the unit files from the inventory. Anything changed by hand since the last run is lost, so prove the inventory still matches the cluster in step 3.3. Collection versions map to CP versions: a newer `confluent.platform` collection upgrades CP during this run [D].
2. **Rolling restart, never parallel.** Set `deployment_strategy: rolling` so running services restart one host at a time [D].
3. **Keep the Agent health gate on.** The Agent role waits for `/readyz` and `/validz` and aborts before touching any CP node if the Cloud leg is broken [T]. Finish the network path first so the gate passes.
4. **Point CP at a DNS alias, not the temporary host.** `usm_agent_url` takes precedence over the host name in the `usm_agent` group [D]. When the Agent moves off the temporary host, you change the DNS record and rerun only the Agent role. No CP restart is needed for the move [I].
5. **No auth between CP and the Agent in dev.** All three auth variables default to `false`, which means unauthenticated [D]. The host firewall limits TCP 10000 to the CP node IPs. Use mTLS in production.

**Impact:** one rolling restart of every controller, broker and Connect worker. With replication factor 3 and `min.insync.replicas=2`, clients see leader movement but no outage. Connect tasks rebalance once per worker. **Rollback:** section 7.

## 2. Gates: stop if any of these fail

| # | Gate | Why | Evidence |
|---|---|---|---|
| G1 | CP **8.1.x or later**, and the cp-ansible collection that built it is **8.1.x or later** | The cp-ansible USM page lists 8.1+ for both. On 7.9.x, the 7.9 branch has the role and it ran in the sandbox, but Confluent doesn't list it. Get written confirmation or use the manual path (`usm-dev-poc-runbook.md`). | [D], [T] |
| G2 | The temporary Agent host runs **RHEL 9** | The cp-ansible USM page says the Agent can't be deployed on RHEL 8. Other Confluent pages say RHEL 8 works from Agent 1.2.0. On a fresh temporary host, pick RHEL 9 and skip the conflict. | [D] |
| G3 | The temporary host has 2 vCPU and 2 GB RAM, and SSH plus sudo from the Ansible control node | Agent minimum; cp-ansible manages it like every other host | [D] |
| G4 | The network path to Cloud works from the temporary host | The health gate aborts the run otherwise. Phases A to C of `usm-dev-poc-runbook.md`, ending with its three checks. | [D], [T] |
| G5 | Inventory matches the running cluster (step 3.3 shows no unexpected diffs) | Principle 1 | [D] |
| G6 | A change window covers a rolling restart of all controllers, brokers and Connect workers | Principle 2 | [D] |

## 3. Prepare

### 3.1 Cloud side

Follow phases A and B of `usm-dev-poc-runbook.md`: Advanced governance, the wizard, the gateway, endpoint, access point and DNS. Download the generated config JSON. You need three values from it [D]:

| JSON field | Inventory variable |
|---|---|
| `FRONTDOOR_URL` plus `:443` | `ccloud_endpoint` |
| `ENVIRONMENT_ID` | `ccloud_environment_id` |
| `SERVICE_ACCOUNT_API_KEY` / `_SECRET` | `ccloud_credential.username` / `.password` |

The Schema Registry key in the JSON isn't used by the Agent. Keep the JSON in your vault.

### 3.2 The temporary host and DNS

1. Build the RHEL 9 host. Confirm ports 9901, 9910, 9999 and 10000 are free.
2. Create the DNS alias, for example `usm-agent.dev.example.internal`, as a CNAME or A record pointing to the temporary host.
3. Open the firewall rules in `usm-manual-vm-setup.md` section 0.7: 10000 inbound from CP node IPs, 9910 from Prometheus if used, 443 outbound to the endpoint IPs, DNS.
4. Run the three network checks at the end of phase C in `usm-dev-poc-runbook.md` **from the temporary host**. All must pass.

### 3.3 Prove the inventory matches the cluster

```bash
cd /path/to/cp-ansible-workdir            # where the cluster's hosts.yml lives
cp -p hosts.yml hosts.yml.pre-usm.$(date +%F)
ansible-galaxy collection list confluent.platform     # must match the CP version running today
grep confluent_package_version hosts.yml              # must equal the running CP version

# Dry run against the CP hosts BEFORE adding USM. Expect no config changes.
ansible-playbook -i hosts.yml confluent.platform.all \
  --tags kafka_controller,kafka_broker,kafka_connect --check --diff | tee pre-usm-check.log
```

Any diff in `server.properties`, `connect-distributed.properties` or unit files means the cluster drifted from the inventory. Fix the inventory to match the cluster, rerun, and only continue when the diff is clean. Package or Java tasks may still report "changed" in check mode; config-file diffs are what matter [T: check mode can't model every task].

### 3.4 Store the Cloud credential in ansible-vault

```bash
ansible-vault create group_vars/all/vault.yml
# contents:
# vault_usm_ccloud_api_key: "<SERVICE_ACCOUNT_API_KEY>"
# vault_usm_ccloud_api_secret: "<SERVICE_ACCOUNT_API_SECRET>"
```

## 4. Edit the inventory

Merge `usm-cp-ansible-inventory-example.yml` into the existing `hosts.yml`:

1. Under `all.vars`, add `deployment_strategy: rolling` if it isn't set, plus the `confluent_usm_agent_package_version`, `ccloud_*`, `usm_agent_*` and `usm_agent_url` variables.
2. Add the new `usm_agent` group with the temporary host.
3. Change nothing else.

Then preview what changes on the CP hosts. Expect only the added `_usm` exporter, catalog and Connect metadata lines:

```bash
ansible-playbook -i hosts.yml confluent.platform.all \
  --tags kafka_controller,kafka_broker,kafka_connect --check --diff | tee usm-check.log
```

## 5. Validate, then deploy

1. **Validate the USM settings** [D]:

   ```bash
   ansible-playbook -i hosts.yml confluent.platform.all --tags=validate_usm_agent_configs --ask-vault-pass
   ```

2. **Deploy the Agent alone first** [T: changed nothing on CP hosts in the sandbox]. This proves the Cloud leg before any CP node restarts:

   ```bash
   ansible-playbook -i hosts.yml confluent.platform.all --tags=usm_agent --limit usm_agent --ask-vault-pass
   ```

   On the temporary host:

   ```bash
   systemctl is-active usm-agent
   usm-agent-validz 9999 /validz && echo "Cloud leg OK"
   sudo ss -ltnp | grep -E ':(9901|9910|9999|10000)\b'   # 9901 on 127.0.0.1 only
   ```

   A 401 means a bad key, a 403 a missing `USMAgent` binding or a region mismatch, and a 503 a broken network path. Stop and fix before step 3.

3. **Deploy to the CP side** with the documented command [D]. This is the rolling restart:

   ```bash
   ansible-playbook -i hosts.yml confluent.platform.all \
     --tags=usm_agent,kafka_controller,kafka_broker,kafka_connect --ask-vault-pass | tee usm-deploy.log
   ```

   Watch for under-replicated partitions between broker restarts from a separate shell:

   ```bash
   watch -n 15 "kafka-topics --bootstrap-server <broker>:9092 --command-config client.properties \
     --describe --under-replicated-partitions | wc -l"
   ```

## 6. Verify and register

1. On each component, check the log [T]:

   ```bash
   grep "Creating http exporter named '_usm'" /var/log/kafka/server.log      # must match
   grep "isn't a known config" /var/log/kafka/server.log | grep -i usm       # must be empty
   ```

2. On the Agent host, confirm CP traffic gets 200, not 503:

   ```bash
   grep 'POST /v1' /var/log/confluent/usm-agent/usm-agent_access.log | tail
   ```

3. Register the Kafka cluster in the Cloud wizard with `cluster.id` [D]:

   ```bash
   sudo grep cluster.id /var/lib/kafka/data/meta.properties
   ```

4. Register Connect with the worker `group.id` [D]:

   ```bash
   sudo grep group.id /etc/kafka/connect-distributed.properties
   ```

5. The cluster card moves from **Metrics delayed** to **Running**. Create a test topic and confirm it appears in Cloud.

## 7. Rollback

1. Restore `hosts.yml.pre-usm.<date>`, the copy without the `usm_agent` group and variables.
2. Rerun the CP side with the restored inventory. This removes the USM lines with another rolling restart [I]:

   ```bash
   ansible-playbook -i hosts.yml confluent.platform.all --tags=kafka_controller,kafka_broker,kafka_connect
   ```

3. Stop the Agent: `sudo systemctl disable --now usm-agent` on the temporary host. cp-ansible documents no uninstall [D].
4. Deregister in Cloud: Connect first, then Kafka (`usm-aws-registration-runbook.md` section 9).

## 8. Moving off the temporary host later

1. Add the permanent host to the `usm_agent` group in place of the temporary host.
2. Run `--tags=usm_agent --limit usm_agent` to install the Agent on it and pass the health gate.
3. Repoint the DNS alias in `usm_agent_url` to the permanent host and wait out the TTL.
4. Stop the Agent on the temporary host.

CP config doesn't change, because `usm_agent_url` still names the alias [I]. The validation play checks CP auth settings against the first Agent in the group, so keep the auth settings identical on both hosts [T].

## 9. Not verified

- This procedure against a real cluster, real RHEL 9, SSH and sudo, and the real Cloud leg.
- CP 7.9.x under cp-ansible for USM, which isn't in Confluent's documented support list.
- Rollback by rerunning without the USM variables (step 7.2) actually removing the rendered lines.
- The DNS-alias move in section 8 without a CP restart.
- Whether cp-ansible's rolling strategy waits for zero under-replicated partitions or only for service health. Watch it yourself in step 5.3.

## Sources

- https://docs.confluent.io/ansible/current/ansible-usm.html
- https://docs.confluent.io/usm/current/manage/sizing.html (`usm_agent_url`, monitoring port)
- https://docs.confluent.io/ansible/current/ansible-upgrade.html (rolling strategy, collection-to-CP version mapping)
- `cp-ansible-rhel8-happy-path.md` section 5 (sandbox results)
- `usm-dev-poc-runbook.md` phases A to C (Cloud and network)
