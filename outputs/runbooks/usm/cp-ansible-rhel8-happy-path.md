# cp-ansible happy path: Confluent Platform on RHEL 8, with USM

Date: 2026-10-19. Target: VM-based CP 7.9.10 or 8.1.6 on RHEL 8, KRaft, optional USM Agent.
**Tested once, in a sandbox:** cp-ansible 7.9.10 and USM Agent 1.2.1 against AlmaLinux 8.10 containers (a RHEL 8 rebuild, aarch64, docker connection, Mac control node, 1 controller + 1 broker + 1 Agent). Results and logs are in `cp-ansible-sandbox/RESULTS.md`. Items marked **[T]** below were verified there. **Still untested:** real RHEL 8 x86_64, SSH and sudo, a RHEL 8 control node, rolling deployment, Connect and Schema Registry, basic auth, CA-signed certs, `skip_restarts`, and acceptance by real Confluent Cloud.

Other tags: **[D]** from Confluent's Ansible docs; **[A]** from the cp-ansible 7.9.x source (commit `ef38742`); **[N]** not verified. Run it on a throwaway replica before anything real.

## 0. Pick versions (one decision, then fix the rest)

| | CP 7.9.x line | CP 8.1.x line |
|---|---|---|
| cp-ansible collection | `confluent.platform:7.9.10` | `confluent.platform:8.1.6` |
| `confluent_package_version` | `7.9.10` | `8.1.6` |
| RHEL 8 control node | Ansible 9.x (ansible-core 2.16) | same |
| USM Agent in cp-ansible | branch default `1.2.1` **[A]**; docs matrix lists `1.0.x-1.1.x` **[D]** | pin `1.2.1` |
| Standard / Platinum support ends | Feb 19, 2027 / Feb 19, 2028 | Oct 15, 2027 / Oct 15, 2028 |

- `confluent_package_version` **is mandatory** from 7.9.10 and 8.1.6. Without it the playbook fails early **[D]**.
- Use the **same minor** for the collection and the CP version **[D]**.
- Details of the version choice are in `wiki/patterns/usm-support-matrix-cp-7-9-vs-8-1.md`. This doc does not repeat them.

## 1. Prepare the control node (RHEL 8)

Requirements **[D]**: Ansible package 7.x or later (not bare ansible-core), **Ansible 9.x is the only version compatible with RHEL 8**, Python 3.10 to 3.12, SSH from the control node to every host, sudo for the SSH user.

```bash
# RHEL 8's default python3 is 3.6, which is too old. Install a supported one.
sudo dnf install -y python3.11 python3.11-pip git          # [N: confirm the package name in your repos]
python3.11 -m venv ~/cp-ansible-venv && . ~/cp-ansible-venv/bin/activate
pip install 'ansible>=9,<10' bcrypt                         # bcrypt is needed for Control Center [D]

ansible-galaxy collection install confluent.platform:7.9.10   # or :8.1.6
```

`ansible.cfg` **[D]**:

```ini
[defaults]
hash_behaviour=merge          # REQUIRED by cp-ansible
remote_tmp=~/.ansible/tmp
[ssh_connection]
pipelining = True
timeout=30
```

- **Air-gapped:** use the collection tarball and a mirrored package repo. The docs have a separate air-gapped page; I did not read it **[N]**.
- **Source from GitHub instead:** `ansible-galaxy collection install git+https://github.com/confluentinc/cp-ansible.git,<branch>-post`. The source directory must not be world-writable or Ansible ignores `ansible.cfg` **[D]**.

## 2. Prepare every managed host (RHEL 8)

| Requirement | Detail | Source |
|---|---|---|
| Python | **3.10 to 3.12 on the target nodes too**, ideally as the system default. Set `ansible_python_interpreter` if it isn't. `python3.11` is in the RHEL 8 AppStream, but you **also need `python3.11-pip` and the pip package `packaging`** on every host (`python3.11 -m pip install packaging`, needs PyPI). Without them the first run fails at "Upgrade pip", because the role installs the 3.6 pip. | [D], [T] |
| Locale | `en_US.UTF-8` required. Minimal images need `glibc-langpack-en` for it. | [D], [T] |
| Time sync | Clock sync on every broker | [D] |
| SSH and sudo | Key-based, passwordless sudo for the deploy user (or use rootless, see below) | [D] |
| Network | Component ports open between hosts. Do **not** co-locate Control Center with a KRaft controller (port 9093 collision) | [D] |
| Users | cp-ansible creates one `cp-<component>` user per component (`cp-kafka` also runs KRaft) | [D] |
| Packages | `packages.confluent.io` reachable, or an internal mirror | [D] |
| Java | **Don't pre-install.** cp-ansible installs `java-17-openjdk`, `openssl`, `unzip` and `python3-pip` itself, so hosts need access to the OS repos or a mirror, not only `packages.confluent.io`. | [T] |
| `/tmp` | Must be **executable**. With a `noexec` `/tmp`, zstd-jni can't load and broker telemetry fails silently until the JVM restarts. Check on hardened RHEL 8 images. | [T] (sandbox artifact, real risk) |

- **Rootless mode:** `rootless_enabled: true` exists, but **the USM Agent is out of scope for rootless deployment** **[D]**. If USM is in scope, use the root path.
- **Verify before touching anything:** `ansible -i hosts.yml all -m ping`, then `ansible-playbook -i hosts.yml confluent.platform.validate_hosts`.

## 3. Inventory skeleton (KRaft, mTLS, RHEL 8)

Based on the shipped `mtls_kraft.yml` and `usm_agent_mtls.yml` samples **[A]**. Placeholders only.

```yaml
all:
  vars:
    ansible_connection: ssh
    ansible_user: <deploy-user>
    ansible_become: true
    ansible_ssh_private_key_file: <path-to-key>
    ansible_python_interpreter: /usr/bin/python3.11    # RHEL 8 default python3 is too old

    confluent_package_version: 7.9.10                  # mandatory. 8.1.6 on the 8.1 line.

    # mTLS between CP components. Both variables are needed from cp-ansible 7.8+ [D].
    ssl_enabled: true
    ssl_mutual_auth_enabled: true
    ssl_client_authentication: required
    # Bring your own CA instead of letting cp-ansible generate self-signed certs:
    # ssl_custom_certs: true
    # ssl_ca_cert_filepath: <path>/caBundle.pem
    # ssl_signed_cert_filepath: "<path>/{{inventory_hostname}}.chain"
    # ssl_key_filepath: "<path>/{{inventory_hostname}}.key"

kafka_controller:
  hosts:
    ctrl1.example.internal:
    ctrl2.example.internal:
    ctrl3.example.internal:
kafka_broker:
  hosts:
    kfk1.example.internal:
    kfk2.example.internal:
    kfk3.example.internal:
schema_registry:
  hosts:
    sr1.example.internal:
kafka_connect:
  hosts:
    connect1.example.internal:
# kafka_rest, ksql, control_center_next_gen as required
```

- Keep it in its own Git repo **[D]**, with secrets in Ansible Vault.
- RBAC, SCRAM, OAuth and Kerberos have separate sample inventories in the repo (`docs/sample_inventories/`). Use those as the starting point, not this skeleton, if the client needs them.

## 4. Install

```bash
ansible-playbook -i hosts.yml confluent.platform.validate_hosts
ansible-playbook -i hosts.yml confluent.platform.all
```

Or component by component, **in this order** **[D]**:

```bash
ansible-playbook -i hosts.yml confluent.platform.all --tags=certificate_authority   # if self-signed TLS
ansible-playbook -i hosts.yml confluent.platform.all --tags=kafka_controller
ansible-playbook -i hosts.yml confluent.platform.all --tags=kafka_broker
ansible-playbook -i hosts.yml confluent.platform.all --tags=schema_registry   # then kafka_rest, kafka_connect, ksql in any order
ansible-playbook -i hosts.yml confluent.platform.all --tags=control_center_next_gen
```

- **`--check --diff` does not work as a preview on a fresh host [T].** It fails at "Get Java Version" because check mode doesn't install Java. It's only useful after a real install, for later changes. So for a brownfield adoption, rehearse with a real run on a replica, then use `--check --diff` for subsequent changes.
- **Self-signed TLS:** put `certificate_authority` in the tag list of **every** scoped run, including the USM run. Otherwise it fails with `Could not find 'generated_ssl_files/snakeoil-ca-1.crt'` **[T]**. cp-ansible writes the generated CA inside the installed collection tree, so reinstalling the collection removes it **[T]**. Back it up, or use custom certs.
- **Unit names on 7.9.10 KRaft [T]:** `confluent-kcontroller` (controller), `confluent-server` (broker), `usm-agent` (Agent).
- **Idempotency [T]:** a rerun reports `changed=2-4` per host (CLI symlink, "Format Storage Directory", log-file touch) with no restarts and no data loss. Don't gate on `changed=0`.
- **`validate_hosts` [T]:** passes as written. Its memory check expects about 7000 MB total on controllers and brokers, so small test VMs may fail it.
- **Deployment strategy:** the default is `parallel`. For production, set the **rolling** strategy so it goes host by host (stop, upgrade, restart, health check). The upgrade doc recommends it **[D]**; the variable names are in `VARIABLES.md` in the repo, which I did not read.
- **Check:** `systemctl status confluent-kcontroller confluent-server` and similar per component. Unit names vary by version **[N]**.

## 5. Add USM (after the base cluster is healthy)

Do the Cloud-side work first (`usm-aws-registration-runbook.md`): Advanced Governance, PrivateLink, service account, generated config JSON.

**RHEL 8 doc conflict, now tested:** the Ansible USM page says the Agent cannot be deployed on RHEL 8 and requires CP and Ansible 8.1.x or later **[D]**. Confluent's versions and Get Started pages say RHEL 8 works from Agent 1.2.0 **[D]**. **Under cp-ansible 7.9.10, the Agent 1.2.1 RPM installed and ran as `usm-agent.service` on AlmaLinux 8.10 with no workaround [T].** The role doesn't enforce the Ansible page's statement, so that page looks outdated. Caveat: AlmaLinux in a container on aarch64 is not proof of Confluent *support* on real RHEL 8 x86_64. Get Confluent to confirm that in writing. If they won't, put the Agent on a RHEL 9 host (the brokers can stay on RHEL 8, inference).

**Gate:** the Agent role waits for `/readyz` and `/validz` to return 200 (3 retries) and **aborts before touching any CP node** if they don't **[T]**. That's the right gate for production, so do the Cloud work first. For a lab with a placeholder host, set **`usm_agent_health_check_enabled: false`** (singular). The global `health_checks_enabled: false` and the plural `usm_agent_health_checks_enabled` do **not** disable it **[T]**.

Add to the inventory (mTLS shown; `usm_agent_mtls.yml` sample **[A]**):

```yaml
all:
  vars:
    confluent_usm_agent_package_version: "1.2.1"       # pin it
    ccloud_endpoint: https://api-<ap-id>.<region>.aws.accesspoint.glb.confluent.cloud:443   # FRONTDOOR_URL + :443
    ccloud_environment_id: env-xxxxx
    ccloud_credential:
      username: "{{ vault_usm_api_key }}"
      password: "{{ vault_usm_api_secret }}"
    usm_agent_basic_auth_enabled: false                # basic OR mTLS, never both [D]
    usm_agent_ssl_enabled: true
    usm_agent_ssl_mutual_auth_enabled: true
usm_agent:
  hosts:
    usm-agent1.example.internal:
```

```bash
ansible-playbook -i hosts.yml confluent.platform.all --tags=validate_usm_agent_configs
# add certificate_authority to the tags if cp-ansible generates the certs (self-signed TLS)
ansible-playbook -i hosts.yml confluent.platform.all --tags=usm_agent,kafka_controller,kafka_broker,kafka_connect
usm-agent-validz        # on the Agent host; 503 until the Cloud side is real
```

What it renders **[T]** (full files are in the cp-ansible sandbox evidence, kept outside the repo):
- **`ccloud.host`** is the host only, with no scheme and no port. `ccloud.port=443` is rendered separately. I did not test an endpoint without `:443`.
- **Brokers and controllers** get the `_usm` exporter lines, `client.base.url=http(s)://<agent>:10000`, and `api.key`/`api.secret=dummy` in no-auth mode. Controllers also get the `_usm.events.*` lines. With mTLS, the keystore and truststore passwords land in `server.properties` (cp-ansible defaults).
- **Agent host:** user `cp-usm-agent` (nologin), group `confluent`. Config directory 750, `secrets/` 700, `ccloud_credential.yaml` 600. Systemd drop-ins `override.conf` (`LimitNOFILE=100000`) and `logging.conf`, logrotate 10M x 5. Logs in `/var/log/confluent/usm-agent/`.
- **World-readable defaults:** the RPM ships `secrets/cp_credential.yaml` (default `admin`, SHA1 hash) and `serverkey_pass.txt` as `0644 root:root`, and Ansible does not fix them. Tighten them yourself, and set `usm_agent_client_username` and `_password` explicitly if you enable basic auth (not tested).
- **mTLS (CP to Agent) works:** 66 completed TLS handshakes with 0 failed client-cert verifications. The Agent's monitoring port 9910 then stopped answering plain HTTP, so read counters on admin port 9901 locally **[T]**.
- **Telemetry reaches the Agent**, which returns 503 "no healthy upstream" while the Cloud host is a placeholder. The broker logs periodic `ERROR ... Failed to send request POST .../v1/metrics` lines. Expect the same noise whenever Cloud is unreachable.
- **Agent down for about 80 s:** the broker stayed active, logged export errors, and produce and consume kept working. Long outages and buffer exhaustion were not tested.
- **Scoped run:** `--tags=usm_agent` alone changes nothing on the controller or broker. Those hosts still run the prerequisite and validation plays (`changed=0`), so they must be reachable in the inventory. Adding `--limit usm_agent` also works.

- The playbooks deploy the Agent **first**, then controllers, brokers and Connect, to avoid "connection refused" **[D]**.
- The validation play checks that every CP node's auth and TLS settings match the **first** Agent in the group **[A]**.
- The Agent host must be reachable only by the CP components that send it data **[D]**.
- Then register the cluster in Cloud (`cluster.id` from `/var/lib/kafka/data/meta.properties`) and Connect (`group.id` from `/etc/kafka/connect-distributed.properties`) **[D]**.

## 6. Day 2

- **Upgrade:** use the rolling strategy, same `hosts.yml` as the install, and bump `confluent_package_version` **[D]**. The upgrade playbooks require the components to have been **originally installed with cp-ansible** and the same inventory **[D]**. That matters for brownfield, see section 7.
- **7.x to 8.x:** Log4j 2 variables must be defined explicitly (custom 7.x log4j config is not converted), and SASL/SCRAM defaults changed from 256 to 512 **[D]**. For archive installs, keep `archive_destination_path` constant across versions **[D]**.
- **Config changes:** edit the inventory, `--check --diff`, then apply per component. Use `skip_restarts` and restart yourself when you need change-window control (`usm_agent_skip_restarts` follows `skip_restarts`) **[A]**.
- **Variable names:** `docs/VARIABLES.md` in the repo is the full list.

## 7. If the cluster was built by hand

Do not run the install playbook against it. See the brownfield notes in the previous discussion: the `cp-discovery` tool does **not** work on KRaft clusters **[D]**; build the inventory from live configs, prove it on a replica with `--check --diff`, then roll out one host at a time. cp-ansible rewrites `server.properties` and unit files, so anything customised outside inventory variables is lost on the first real run.

## 8. Not verified

- **Real RHEL 8 x86_64**, SSH and sudo (the sandbox used the docker connection as root), and a RHEL 8 control node (a Mac was used).
- **Rolling deployment**, `skip_restarts`, Connect, Schema Registry, basic auth, CA-signed certs, and the air-gapped procedure.
- **Acceptance of telemetry by real Confluent Cloud.** The upstream was a placeholder.
- **Mismatch behaviour of the validation play** (only the passing case was run), an endpoint without `:443`, and CP 8.1.6 (only 7.9.10 was tested).
- Whether Confluent supports the Agent on RHEL 8 under cp-ansible. It runs, but support is a separate question.
- A `python3.11` build of `packaging` from an OS repo instead of PyPI, for air-gapped hosts.

## Sources

- https://docs.confluent.io/ansible/current/ansible-requirements.html
- https://docs.confluent.io/ansible/current/ansible-download.html
- https://docs.confluent.io/ansible/current/ansible-prepare.html
- https://docs.confluent.io/ansible/current/ansible-install.html
- https://docs.confluent.io/ansible/current/ansible-usm.html
- https://docs.confluent.io/ansible/current/ansible-upgrade.html
- https://docs.confluent.io/ansible/current/ansible-discovery.html
- cp-ansible `7.9.x`: `docs/sample_inventories/mtls_kraft.yml`, `usm_agent/*`, `roles/usm_agent/`, `roles/variables/`
