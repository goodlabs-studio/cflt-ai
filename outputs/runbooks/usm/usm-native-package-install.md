# Installing the USM Agent as an OS package without Ansible (derived)

Date: 2026-10-19. Agent 1.2.1, amd64. **Not a documented or Confluent-supported procedure.** Confluent's USM docs name only CFK and Ansible as toolsets. This is derived from (1) the public package repo, (2) the contents of the 1.2.1 RPM and tarball, and (3) the cp-ansible `usm_agent` role (branch `7.9.x`, commit `ef38742`, read from a full clone, not a summary).

Tags: **[P]** observed in the package; **[A]** observed in cp-ansible source; **[N]** not verified.

## Findings

1. **Public repo, no Confluent account needed [P].** `https://packages.confluent.io/confluent-usm-agent/`.
   - RPM repo: `/rpm/` (with `/rpm/repodata/`, so it works as a yum/dnf repo). Key: `/rpm/archive.key`.
   - Tarball: `/archive/confluent-usm-agent-<ver>-<arch>.tar.gz`, with `.sha256.txt` and `.asc`.
   - Layout: versions below 1.3 are flat (`/rpm/`). From 1.3 onward the path gets a `<major.minor>/` segment (`/rpm/1.3/`) **[A]**. Check this before pinning a newer Agent.
2. **Verified 1.2.1 artifacts.** The tarball's SHA256 matches the published `.sha256.txt`. The RPM's signature verifies after importing `archive.key` (`rpm -K` reports `digests signatures OK`).
3. **The package is self-contained [P].** It ships:

   | Path | What |
   |---|---|
   | `/lib/systemd/system/usm-agent.service` | systemd unit |
   | `/usr/bin/usm-agent-start`, `usm-agent-configgen`, `usm-agent-validz`, `usm-agent-logcollector`, `usm-agent-logparser` | wrappers and tools |
   | `/usr/libexec/confluent/usm-agent/envoy` | Envoy binary |
   | `/etc/confluent/usm-agent/usm-agent.properties` | default config (Cloud host and environment ID empty) |
   | `/etc/confluent/usm-agent/templates/*.tmpl.yaml` | Envoy config templates |
   | `/etc/confluent/usm-agent/secrets/{ccloud_credential,cp_credential}.yaml`, `serverkey_pass.txt` | placeholder credential files |

4. **No scriptlets, no dependencies [P].** `rpm -qp --scripts` is empty and the only requirements are rpm internals. So the RPM **does not create a service user, does not enable the service, and does not mark config files as `%config`**.
5. **The unit [P]:**

   ```ini
   [Service]
   Type=simple
   ExecStart=/usr/bin/usm-agent-start
   Restart=always
   RestartSec=5
   KillMode=mixed
   LimitNOFILE=65536
   LimitNPROC=4096
   ```

   There is **no `User=`**, so the shipped unit runs as root. cp-ansible fixes that with a drop-in (below).
6. **What cp-ansible adds on top [A]:**
   - Creates the user `cp-usm-agent`, and a drop-in `/etc/systemd/system/usm-agent.service.d/override.conf` with `User=`, `Group=` and `LimitNOFILE=100000`.
   - Writes `usm-agent.properties` (mode 644), `ccloud_credential.yaml` (600), `cp_credential.yaml` (600), and a logging drop-in plus logrotate. Logs go to `/var/log/confluent/usm-agent/`.
   - Installs the package with `yum` pinned as `confluent-usm-agent-<version>`, runs `update-ca-trust`, starts and enables the service, then polls `/healthz`, `/readyz` and `/validz` on the control-plane port.
   - Also supports an **archive (tarball) install**, setting `ExecStart` and the env vars `USM_AGENT_CONFIG_DIR`, `USM_AGENT_BIN_DIR`, `USM_AGENT_ENVOY_DIR` to a `confluent-usm-agent-<ver>` directory. The start script honours all three **[P]**.

## Derived manual procedure (RPM)

```bash
# 1. Repo (RHEL 8/9). gpgcheck on; key is the one verified above.
cat >/etc/yum.repos.d/confluent-usm-agent.repo <<'EOF'
[confluent-usm-agent]
name=Confluent USM Agent
baseurl=https://packages.confluent.io/confluent-usm-agent/rpm
gpgcheck=1
gpgkey=https://packages.confluent.io/confluent-usm-agent/rpm/archive.key
enabled=1
EOF
# Air-gapped: mirror /rpm/ internally, or download the .rpm and `dnf install ./confluent-usm-agent-1.2.1-amd64.rpm`.

dnf install -y ca-certificates confluent-usm-agent-1.2.1   # pin the version, as cp-ansible does

# 2. Service user and drop-in (the package ships neither)
useradd --system --no-create-home --shell /sbin/nologin cp-usm-agent
install -d -o cp-usm-agent -g cp-usm-agent -m 750 /var/log/confluent/usm-agent
mkdir -p /etc/systemd/system/usm-agent.service.d
cat >/etc/systemd/system/usm-agent.service.d/override.conf <<'EOF'
[Service]
User=cp-usm-agent
Group=cp-usm-agent
LimitNOFILE=100000
EOF

# 3. Config: edit /etc/confluent/usm-agent/usm-agent.properties
#    confluent.usm-agent.ccloud.environment-id=<ENVIRONMENT_ID>
#    confluent.usm-agent.ccloud.host=<FRONTDOOR_URL host, no scheme/port>   [N: exact form; cp-ansible passes the host]
#    confluent.usm-agent.ccloud.port=443
#    (other keys: see usm-manual-vm-setup.md section 2)
# 4. Credential: /etc/confluent/usm-agent/secrets/ccloud_credential.yaml with "Basic base64(key:secret)"
# The RPM ships secrets/* as 644 root:root. Tighten BEFORE writing real values (matches cp-ansible).
chown -R cp-usm-agent:cp-usm-agent /etc/confluent/usm-agent
chmod 750 /etc/confluent/usm-agent
chmod 700 /etc/confluent/usm-agent/secrets
chmod 600 /etc/confluent/usm-agent/secrets/*

systemctl daemon-reload
systemctl enable --now usm-agent
usm-agent-validz 9999 /validz        # script takes <port> <path>; checks localhost
```

The default log destination for the shipped unit is the journal (`SyslogIdentifier=usm-agent`). cp-ansible's logging drop-in is **not reproduced here** **[N]**. Use `journalctl -u usm-agent` until you decide how to forward logs.

## Tested on RHEL 8 (2026-10-19)

Environment: `almalinux/8-init` container (AlmaLinux 8.10, a RHEL 8 rebuild) with real systemd as PID 1, native **aarch64** (no emulation), on Docker Desktop. A container is not a VM, so kernel, cgroup and SELinux behaviour is not representative. Only `packages.confluent.io` was contacted. The Cloud host was the placeholder `...glb.confluent.cloud.invalid`.

| Step | Result |
|---|---|
| Install from the yum repo above with `gpgcheck=1` | **Worked.** The key imported and `confluent-usm-agent-1.2.1-1.aarch64` installed (the aarch64 RPM exists, not just amd64). |
| `useradd` + drop-in + edit `usm-agent.properties` + credential file | **Worked.** |
| `systemctl enable --now usm-agent` | **Active (running)** as `cp-usm-agent`, Envoy as the main process, about 29 MB RSS. |
| `/healthz` | 200 |
| `/readyz`, `/validz`, `usm-agent-validz 9999 /validz` | **503, rc=1**, as expected: the Cloud host does not resolve. `envoy_cluster_membership_total{envoy_cluster_name="ccloud"}=0`. |
| POST `/v1/metrics`, `/v1/events` | 503 `NoHealthyUpstream`. Any other path returns 404. |
| Real CP 8.1.6 sandbox (controller, 2 brokers, Connect) pointed at this Agent | **52 telemetry POSTs received** in about 90 s (`/v1/metrics` and `/v1/events`), all 503 upstream. Same behaviour as the container Agent. |

What this proves: the RPM installs and runs under systemd on RHEL 8 with the Agent 1.2.x, the derived steps are sufficient to get it running, and CP 8.1.6 delivers telemetry to it. **What it does not prove:** registration, the Cloud leg, mTLS, behaviour on a real RHEL 8 VM with SELinux enforcing, or CP 7.9.x.

Notes from the run:
- `ss` is not in the minimal image, so use `curl` or `/dev/tcp` for port checks.
- Logs went to the journal (`journalctl -u usm-agent`), and the access log lines appear there too.
- `usm-agent-validz` returned a non-zero exit code when Cloud was unreachable, so it works as a readiness gate.

## Permissions and secrets

cp-ansible values are from the `usm_agent` role [A]; the RPM defaults are from the package [P].

| Path | cp-ansible | RPM default |
|---|---|---|
| `/etc/confluent/usm-agent/` (config dir) | 750 `cp-usm-agent` | root |
| `usm-agent.properties` | 644 `cp-usm-agent` | 644 root |
| `secrets/` | **700** `cp-usm-agent` | root |
| `secrets/ccloud_credential.yaml`, `cp_credential.yaml` | **600** `cp-usm-agent` | **644 root** (world-readable) |
| TLS key, cert, keystore, key password file | 600 `cp-usm-agent` | n/a |

- **The RPM ships the secrets directory files world-readable.** Tighten them before putting real values in, or anyone with a local shell can read them.
- **The Cloud credential is encoded, not encrypted:** `Basic base64(key:secret)`. Reading the file gives the service account's API key, which holds `USMAgent` and `DataSteward`.
- **`cp_credential.yaml` holds SHA1 hashes.** Treat as secret.
- **Port 9901 (admin) is unauthenticated.** Bind or firewall it to localhost.
- **The downloaded config JSON also carries the Schema Registry key and secret**, which the Agent does not need. Keep it in a vault, not on the Agent host.
- **With CP-side basic auth**, the broker, controller and Connect properties files hold the Agent password in plaintext. Restrict them (640, service-user group). With no auth, the `dummy` values are not secret.
- **Account hygiene:** non-login service user (`/sbin/nologin`), restricted `sudo`, and a plan to rotate the API key. Container route: bind-mounted files need the same modes, readable by the container user.
- The `usm-agent.properties` file itself holds no secrets, only file paths, so 644 is acceptable. Not tested here: SELinux contexts, which can block the service from reading these files even when the modes are correct.

## Does the Agent need its own server?

**Technically, no.** Nothing in the package or the cp-ansible role forces a separate host:
- The RPM has no dependencies and no conflicts, and the service is an ordinary systemd unit.
- cp-ansible's `usm_agent` is just an inventory host group. The validation play checks only that the Cloud credentials are set, and that the auth and TLS settings on Kafka, controller and Connect hosts match the Agent's. It has no rule against a host being in both groups **[A]**.

**Operationally, a separate host is the safer default**, and it's what the docs describe (one Agent for an environment, 2 vCPU and 2 GB):
- The Agent's admin port 9901 is unauthenticated, and it handles the Cloud API key. A dedicated host keeps that off your brokers.
- Default ports 9999, 10000, 9910 and 9901 are configurable. **Correction:** an earlier version of this doc said 9999 collides with a common Kafka JMX port. cp-ansible's defaults don't use it (Jolokia 7770-7777, JMX exporter 8075-8080) **[A]**, so no default collision. Still check for a custom `JMX_PORT` in your estate and for anything else on those four ports **[N]**.
- An Agent restart or resource spike on a broker host affects the broker.
- HA needs two Agents, so you'd need a second host anyway.

If co-locating (for a test, or because a server request is slow), give the Agent its own user, move any port that collides, and treat it as a risk accepted in writing. Confluent has not said co-location is supported.

## Not verified

- The Agent running on RHEL 8 with this package (the docs say native from 1.2.0; I inspected the package in a Rocky 9 container and did not run it).
- The exact `ccloud.host` format, the logging drop-in, and the 1.3+ repo layout in practice.
- Whether Confluent supports a package installed this way. Ask in writing.

## Sources

- https://packages.confluent.io/confluent-usm-agent/ (rpm, archive, repodata, archive.key)
- cp-ansible, branch `7.9.x`: `roles/usm_agent/`, `roles/common/defaults/main.yml`, `roles/variables/vars/main.yml`, `playbooks/usm_agent.yml`, `playbooks/validations/validate_usm_agent_configs.yml`
