# USM dev POC: one Agent on the Control Center host reports on-prem CP to Confluent Cloud over AWS PrivateLink

Date: 2026-12-02. Status: **not executed**. Each step comes from the Confluent docs, the local sandbox or inference, and the tags say which. Agent 1.2.1, CP 7.9.6+ or 8.1.0+ on KRaft, RHEL 8 or 9 VMs.

Tags: **[V]** verified in the local sandbox (containers, placeholder Cloud host); **[D]** stated in Confluent docs; **[I]** inferred, or standard AWS behavior that Confluent's USM docs don't cover; **[N]** not verified.

## 1. What this builds and the rules it follows

The CP dev cluster runs on plain VMs on-prem. One USM Agent runs on the existing Control Center host. CP nodes send telemetry and metadata to the Agent on TCP 10000. The Agent forwards it to Confluent Cloud over AWS PrivateLink on TCP 443. Message data never leaves the network. Topic metadata, connector configs and metrics do [D].

```mermaid
flowchart LR
  subgraph onprem[On-prem]
    CP[Brokers, controllers, Connect workers] -- "TCP 10000" --> AG[USM Agent on Control Center host]
    DNS[On-prem DNS]
  end
  subgraph aws[AWS VPC, same region as the Cloud gateway]
    EP[VPC interface endpoint]
    R53[Route 53 private zone + Resolver inbound endpoint]
  end
  AG -- "TCP 443 over Direct Connect / VPN" --> EP
  DNS -- "TCP/UDP 53, access point zone only" --> R53
  EP --> CC[Confluent Cloud environment, Advanced governance]
```

Design rules for the POC:

1. **One Agent, no HA.** USM, Control Center and CP all retire when the cloud migration finishes, so the POC buys the minimum. A second Agent is a production decision, not a POC one.
2. **No auth on the CP-to-Agent leg in dev; the host firewall is the control.** The no-auth config is the only one proven in the sandbox [V]. The basic-auth and mTLS key names haven't been tested (see `usm-manual-vm-setup.md` section 3). Scope TCP 10000 to the CP node IPs only. A production rollout uses mTLS.
3. **Control Center stays.** USM gives visibility and governance in Cloud. It doesn't manage CP, so Control Center stays until CP is gone.
4. **Manual, not cp-ansible, and not a pipeline yet.** The manual path is unsupported unless Confluent confirms otherwise [D: the docs name only CFK and cp-ansible]. Record that question as pending (step 1.4) and proceed for dev.

Who does what:

| Phase | Owner | Typical lead time |
|---|---|---|
| A. Cloud setup | Cloud OrgAdmin | Same day; config generation takes up to 20 minutes |
| B. AWS network | AWS account owner | Same day once the gateway exists |
| C. On-prem network | Network and DNS teams | Change-ticket dependent, usually the longest phase |
| D. Agent install | Linux admin on the Control Center host | 1 hour |
| E. CP wiring | CP admin | One change window for a rolling restart |
| F. Register and validate | Cloud OrgAdmin with the CP admin | 30 minutes |

Start phases A and C in parallel: C waits on change tickets, and B needs the gateway from A.

## 2. Phase 0: before you start

1. Work through the checklist in `usm-manual-vm-setup.md` section 0 and fill in its values table (0.6). Everything below uses those variable names.
2. Confirm the Control Center host has room for the Agent: at least 2 vCPU and 2 GB RAM free on top of Control Center's own load [D]. Control Center is memory-heavy, so check `free -g` and its heap first. If the host is tight, put the Agent on another utility VM. Nothing else in this runbook changes.
3. Confirm ports 9901, 9910, 9999 and 10000 are free on that host. None of them overlap Control Center's defaults, but check for a custom `JMX_PORT` [D]:

   ```bash
   sudo ss -ltnp | grep -E ':(9901|9910|9999|10000)\b' || echo "all four free"
   ```

4. Send Confluent the support question in writing: is a hand-applied Agent and CP config on VMs supported? Record the answer as pending for dev.
5. Open the change tickets for phase C now, using the firewall table in `usm-manual-vm-setup.md` section 0.7 (rules R1 to R7).

## 3. Phase A: Confluent Cloud

Run from an operator workstation with Confluent CLI 4.39 or later [N] and `OrgAdmin`.

```bash
export ENV_ID=env-xxxxx        # the existing dev environment
export AWS_REGION=us-east-1    # must match the VPC that will hold the endpoint
confluent login
confluent environment use $ENV_ID
```

1. **Upgrade the environment to Advanced governance.** This is billed. Confirm the cost owner before running it [D].

   ```bash
   confluent environment update $ENV_ID --governance-package advanced
   ```

2. **Start the wizard.** Console, environment, **Clusters**, **Start Unified Stream Manager setup**, **New agent** [D]. Let the wizard create the service account: it assigns `USMAgent`, `DataSteward` and both API keys automatically, which avoids the inferred CLI flags in `usm-aws-registration-runbook.md` 3.7.
3. **Create the Ingress PrivateLink Gateway** in `$AWS_REGION`, in the wizard or by CLI [D, `--environment` I]:

   ```bash
   confluent network gateway create usm-dev-gateway \
     --cloud aws --region $AWS_REGION --type ingress-privatelink \
     --environment $ENV_ID
   ```

   Record the gateway ID (`gw-...`) and the **PrivateLink Service ID** (`com.amazonaws.vpce.<region>.vpce-svc-...`). Go straight to phase B. A gateway left in `CREATED` without an access point goes `EXPIRED` and has to be recreated [D].

## 4. Phase B: AWS network

Run with AWS CLI v2 in the account that owns the VPC the on-prem network already routes to. Full detail, including the troubleshooting table, is in `usm-aws-registration-runbook.md` 3.4 to 3.6.

```bash
export VPC_ID=vpc-xxxxxxxx
export SUBNET_IDS="subnet-aaaa subnet-bbbb"   # one per AZ, reachable from on-prem
export SVC_NAME=com.amazonaws.vpce.us-east-1.vpce-svc-xxxxxxxxxxxxxxxxx   # from phase A step 3
export ONPREM_AGENT_CIDR=10.20.30.40/32       # the Agent host's IP as the VPC sees it
```

1. **Confirm VPC DNS settings** [D]. Both must return `true`:

   ```bash
   aws ec2 describe-vpc-attribute --vpc-id $VPC_ID --attribute enableDnsSupport
   aws ec2 describe-vpc-attribute --vpc-id $VPC_ID --attribute enableDnsHostnames
   ```

2. **Create the endpoint security group** with inbound TCP 443 and 9092 from the Agent host (rule R4) [D]. Port 80 is optional and not needed.

   ```bash
   SG_ID=$(aws ec2 create-security-group --group-name usm-dev-vpce \
     --description "USM Agent to Confluent PrivateLink endpoint" \
     --vpc-id $VPC_ID --region $AWS_REGION --query GroupId --output text)
   aws ec2 authorize-security-group-ingress --group-id $SG_ID --region $AWS_REGION \
     --ip-permissions "IpProtocol=tcp,FromPort=443,ToPort=443,IpRanges=[{CidrIp=$ONPREM_AGENT_CIDR}]" \
                      "IpProtocol=tcp,FromPort=9092,ToPort=9092,IpRanges=[{CidrIp=$ONPREM_AGENT_CIDR}]"
   ```

3. **Create the VPC interface endpoint with private DNS off** [D]. Private DNS on is the most common cause of wrong-IP failures.

   ```bash
   VPCE_ID=$(aws ec2 create-vpc-endpoint --vpc-id $VPC_ID --region $AWS_REGION \
     --vpc-endpoint-type Interface --service-name $SVC_NAME \
     --subnet-ids $SUBNET_IDS --security-group-ids $SG_ID \
     --private-dns-enabled false --query VpcEndpoint.VpcEndpointId --output text)
   VPCE_DNS=$(aws ec2 describe-vpc-endpoints --vpc-endpoint-ids $VPCE_ID --region $AWS_REGION \
     --query 'VpcEndpoints[0].DnsEntries[0].DnsName' --output text)
   # The ENI IPs are what the on-prem firewall rule R3 must allow
   aws ec2 describe-network-interfaces --region $AWS_REGION \
     --filters Name=vpc-endpoint-id,Values=$VPCE_ID \
     --query 'NetworkInterfaces[].PrivateIpAddress' --output text
   ```

   Send the ENI IPs to the network team for rule R3.

4. **Create the Access Point** [D, `--environment` I]. The gateway and access point move to `READY` once AWS accepts the connection.

   ```bash
   confluent network access-point private-link ingress-endpoint create usm-dev-ap \
     --cloud aws --gateway gw-xxxxx --vpc-endpoint-id $VPCE_ID --environment $ENV_ID
   ```

5. **Create the private hosted zone and wildcard CNAME** [D for the records, I for the CLI form]. Take the FrontDoor host from the gateway in the Console, for example `api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud`. Drop `api-` and `.glb` to get the zone name.

   ```bash
   export FRONTDOOR_HOST=api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud
   export ZONE_NAME=ap123.us-east-1.aws.accesspoint.confluent.cloud
   ZONE_ID=$(aws route53 create-hosted-zone --name $ZONE_NAME \
     --caller-reference usm-dev-$(date +%s) \
     --vpc VPCRegion=$AWS_REGION,VPCId=$VPC_ID \
     --hosted-zone-config PrivateZone=true,Comment="USM dev access point" \
     --query HostedZone.Id --output text)
   aws route53 change-resource-record-sets --hosted-zone-id $ZONE_ID --change-batch '{
     "Changes":[{"Action":"CREATE","ResourceRecordSet":{
       "Name":"*.'"$ZONE_NAME"'","Type":"CNAME","TTL":60,
       "ResourceRecords":[{"Value":"'"$VPCE_DNS"'"}]}}]}'
   ```

6. **Create a Route 53 Resolver inbound endpoint** if the VPC doesn't already have one [I: standard AWS hybrid DNS; Confluent's USM docs cover only resolution inside the VPC]. Many estates already run one for other private zones. Reuse it if so, and skip this step.

   ```bash
   RSLV_SG=$(aws ec2 create-security-group --group-name usm-dev-r53-inbound \
     --description "On-prem DNS to Route 53 Resolver inbound" \
     --vpc-id $VPC_ID --region $AWS_REGION --query GroupId --output text)
   export ONPREM_DNS_CIDR=10.20.0.53/32   # each on-prem DNS server; repeat the rules per server
   aws ec2 authorize-security-group-ingress --group-id $RSLV_SG --region $AWS_REGION \
     --ip-permissions "IpProtocol=udp,FromPort=53,ToPort=53,IpRanges=[{CidrIp=$ONPREM_DNS_CIDR}]" \
                      "IpProtocol=tcp,FromPort=53,ToPort=53,IpRanges=[{CidrIp=$ONPREM_DNS_CIDR}]"
   aws route53resolver create-resolver-endpoint --region $AWS_REGION \
     --name usm-dev-inbound --direction INBOUND \
     --creator-request-id usm-dev-$(date +%s) \
     --security-group-ids $RSLV_SG \
     --ip-addresses SubnetId=subnet-aaaa SubnetId=subnet-bbbb
   aws route53resolver list-resolver-endpoint-ip-addresses --region $AWS_REGION \
     --resolver-endpoint-id rslvr-in-xxxxx --query 'IpAddresses[].Ip' --output text
   ```

   Send the resolver IPs to the DNS team for phase C.

**Rollback for phase B:** delete in reverse order: the CNAME, the zone, the access point, the endpoint, the security groups, then the resolver endpoint if you created it. Commands are in `usm-aws-registration-runbook.md` section 9.

## 5. Phase C: on-prem network

This phase is change tickets, not commands, and none of it has been tested [I]. Without it the Agent can't resolve or reach the endpoint, and returns 503 `NoHealthyUpstream` on every request.

1. **Routing.** The Agent host must reach the endpoint ENI IPs from phase B step 3 over Direct Connect or site-to-site VPN. Confirm the VPC subnets holding the ENIs are in the routes advertised to on-prem, and that the return route covers the Agent host.
2. **DNS forwarding.** On the on-prem DNS servers, add a conditional forwarder for **the access point zone only** (`$ZONE_NAME`, for example `ap123.us-east-1.aws.accesspoint.confluent.cloud`) to the Resolver inbound IPs. Don't forward all of `confluent.cloud`. The public `api-...glb.confluent.cloud` name must keep resolving through normal public DNS, because public DNS returns the CNAME into the private zone [D for the two-step resolution].
3. **Firewall.** Apply rules R1 to R7 from `usm-manual-vm-setup.md` section 0.7. On the Control Center host itself, R1 (10000 from CP node IPs) and R2 (9910 from Prometheus, if anything scrapes the Agent) are new inbound openings. The firewalld commands are in that section.
4. **Proxy bypass.** If outbound HTTPS is forced through a proxy, add the FrontDoor host and the endpoint ENI IPs to the bypass list. The Agent has no documented proxy setting (checked 2026-12-02), and a proxy can't reach a private endpoint anyway.

**Check from the Control Center host before phase D.** All three must pass:

```bash
# 1. Two-step resolution ends on a private IP that matches an endpoint ENI
dig +short $FRONTDOOR_HOST
# 2. TCP 443 is open to the endpoint
timeout 5 bash -c "</dev/tcp/$FRONTDOOR_HOST/443" && echo "443 open"
# 3. TLS completes; any HTTP code, even 401 or 404, proves the path
curl -sS -o /dev/null -w '%{http_code}\n' https://$FRONTDOOR_HOST:443
```

| Result | Cause |
|---|---|
| `dig` returns nothing or NXDOMAIN | The forwarder is missing, or the zone name still has `api-` or `.glb` in it |
| `dig` returns public IPs | The private zone isn't answering: the forwarder points at the wrong IPs, or the zone isn't associated with the VPC |
| Private IP, but 443 times out | Routing, the on-prem firewall (R3) or the endpoint security group (R4) |
| `curl` goes through a proxy | Proxy bypass is missing |

## 6. Phase D: install and start the Agent on the Control Center host

1. **Download the config JSON.** In the wizard's **Deploy USM agent** page, click **Generate configuration file**, which takes up to 20 minutes, then download it [D]. Store it in your vault. It holds the Cloud key, which the Agent needs, and the Schema Registry key, which it doesn't. Don't leave it on the host.
2. **Install the RPM, the service user and the systemd drop-in.** Follow the "Derived manual procedure" in `usm-native-package-install.md` up to, but not including, `systemctl enable --now` [V in an AlmaLinux 8 container]. For an air-gapped host, use the mirrored-RPM line in that procedure.
3. **Lock down the secrets directory before writing any real value** [V]. The RPM ships the files world-readable.

   ```bash
   sudo chown -R cp-usm-agent:cp-usm-agent /etc/confluent/usm-agent
   sudo chmod 750 /etc/confluent/usm-agent
   sudo chmod 700 /etc/confluent/usm-agent/secrets
   sudo chmod 600 /etc/confluent/usm-agent/secrets/*
   ```

4. **Write `/etc/confluent/usm-agent/usm-agent.properties`.** Use the values from the config JSON. `ccloud.host` is `FRONTDOOR_URL` without `https://` and `:443` [I].

   ```properties
   confluent.usm-agent.listener.admin.port=9901
   confluent.usm-agent.listener.monitoring.port=9910
   confluent.usm-agent.listener.controlplane.port=9999
   confluent.usm-agent.listener.dataplane.port=10000
   confluent.usm-agent.ip.dual.stack.enabled=auto

   # CP -> Agent: no auth in dev. Host firewall rule R1 limits 10000 to CP node IPs.
   confluent.usm-agent.listener.dataplane.basic.auth.enabled=false
   confluent.usm-agent.listener.dataplane.ssl.enabled=false

   # Agent -> Cloud: basic auth with the service account's Cloud key, TLS to the PrivateLink endpoint
   confluent.usm-agent.ccloud.environment-id=env-xxxxx
   confluent.usm-agent.ccloud.host=api-ap123.us-east-1.aws.accesspoint.glb.confluent.cloud
   confluent.usm-agent.ccloud.port=443
   confluent.usm-agent.ccloud.ssl.enabled=true
   confluent.usm-agent.ccloud.ssl.trusted.ca.location=/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem
   confluent.usm-agent.ccloud.basic.auth.credential.location=/etc/confluent/usm-agent/secrets/ccloud_credential.yaml
   ```

5. **Write the Cloud credential** from `SERVICE_ACCOUNT_API_KEY` and `SERVICE_ACCOUNT_API_SECRET` in the JSON. Read the secret from your vault rather than typing it on the command line, so it stays out of shell history.

   ```bash
   read -rs -p "Cloud API key: " K; echo; read -rs -p "Cloud API secret: " S; echo
   B64=$(printf '%s:%s' "$K" "$S" | base64 -w0); unset K S
   sudo -u cp-usm-agent tee /etc/confluent/usm-agent/secrets/ccloud_credential.yaml >/dev/null <<EOF
   resources:
     - "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret"
       name: credential
       generic_secret:
         secret:
           inline_string: "Basic ${B64}"
   EOF
   unset B64
   sudo chmod 600 /etc/confluent/usm-agent/secrets/ccloud_credential.yaml
   ```

6. **Start the Agent and check the Cloud leg** [D for `usm-agent-validz`, V for the rest]:

   ```bash
   sudo systemctl enable --now usm-agent
   systemctl is-active usm-agent
   usm-agent-validz 9999 /validz && echo "Cloud leg OK"
   sudo ss -ltnp | grep 9901          # must show 127.0.0.1:9901 only
   curl -s localhost:9910/stats/prometheus | grep 'envoy_cluster_membership_total{envoy_cluster_name="ccloud"}'
   ```

   `validz` must return success and the `ccloud` membership must be above 0. A 401 means a bad key. A 503 means phase C isn't finished: go back to its checks. A 403 means a missing `USMAgent` binding or a region mismatch [D]. Don't start phase E until `validz` passes.

**Impact on Control Center:** none expected. The Agent is a separate Envoy process with its own ports and user, about 30 MB RSS in the sandbox [V]. **Rollback:** `sudo systemctl disable --now usm-agent && sudo dnf remove confluent-usm-agent`.

## 7. Phase E: wire CP to the Agent and roll-restart

**Impact:** a rolling restart of every controller, broker and Connect worker. With replication factor 3 and `min.insync.replicas=2`, producers see leader movement but no unavailability. Connect tasks rebalance once per worker restart. **Rollback:** remove the added lines, restore the original Connect `metric.reporters`, and roll-restart again.

1. **Back up each properties file** on every node before editing:

   ```bash
   sudo cp -p /etc/kafka/server.properties /etc/kafka/server.properties.pre-usm.$(date +%F)
   ```

2. **Add the config blocks** from `usm-manual-vm-setup.md` section 3 with `<AGENT>` set to the Control Center host's FQDN and `http://`. That section has the sandbox-corrected keys, so use it rather than section 5 of the registration runbook:
   - brokers get the `_usm` block and the consumer-lag lines;
   - controllers get the `_usm` block and the catalog events block;
   - Connect workers get the Connect block, with `metric.reporters` merged with the value recorded in prereq D7, not replaced.
3. **Confirm each node can reach the Agent** before restarting it:

   ```bash
   timeout 5 bash -c "</dev/tcp/<AGENT>/10000" && echo "10000 open"
   ```

4. **Roll-restart in this order:** controllers one at a time, waiting for quorum after each; then brokers one at a time, waiting for zero under-replicated partitions; then Connect workers. The order is the normal rolling discipline; the docs give none specific to USM [N].

   ```bash
   kafka-metadata-quorum --bootstrap-controller <controller>:9093 describe --status
   kafka-topics --bootstrap-server <broker>:9092 --describe --under-replicated-partitions
   ```

5. **Check each node's log after its restart** [V]. The first must match; the other two must return nothing:

   ```bash
   grep "Creating http exporter named '_usm'" <component>.log
   grep "isn't a known config" <component>.log | grep -i usm
   grep "No EventEmitter configured" <controller>.log
   ```

6. **Confirm traffic on the Agent.** Requests to `/v1/metrics` and `/v1/events` must show status 200, not 503:

   ```bash
   journalctl -u usm-agent --since "10 min ago" | grep 'POST /v1'
   ```

If CP is on 7.9.x, watch this phase closely: the keys were proven only on 8.1.6 [V].

## 8. Phase F: register and validate

1. **Register the Kafka cluster** in the wizard with `cluster.id` from `meta.properties` on any broker or controller [D]:

   ```bash
   sudo grep cluster.id /var/lib/kafka/data/meta.properties   # adjust to your log.dirs
   ```

2. Watch the cluster card go from **Metrics delayed** to **Running**, about one metrics interval (60 seconds) later [D].
3. **Create a test topic** on the CP cluster and confirm it appears under the environment in Cloud. If it doesn't, check the controller log for `TelemetryClientException` or `UnknownHostException`.
4. **Register Connect** from the cluster's Connector page with the worker `group.id`. Register the Kafka cluster first [D]. Before you do, confirm connector secrets sit only in `PASSWORD`-typed properties, because connector configs are sent to Cloud.
5. **Record the results** against the pass/fail test plan in `usm-quickstart-guide.md`.

## 9. Teardown

Use `usm-aws-registration-runbook.md` section 9: deregister Connect, then Kafka, remove the CP config and roll-restart, stop the Agent, then delete the Cloud service account, the access point and gateway, then the AWS resources. Also remove the on-prem DNS forwarder and firewall rules. Check with the governance cost owner whether the environment can drop back from Advanced [N].

## 10. Not verified

- Every on-prem step in phase C, and the Resolver inbound endpoint in phase B step 6.
- The real Cloud leg: `validz` success, registration and data appearing in Cloud. The sandbox only ever reached a placeholder host.
- The Agent on a real RHEL VM with SELinux enforcing, and next to a running Control Center.
- The CP keys on 7.9.x.
- Whether Confluent supports this manual configuration.
- Agent behavior behind an outbound proxy.

## Sources

- `usm-manual-vm-setup.md` (prereqs, firewall rules, CP config blocks)
- `usm-aws-registration-runbook.md` (Cloud and AWS detail, troubleshooting, teardown)
- `usm-native-package-install.md` (RPM install, permissions)
- `usm-quickstart-guide.md` (test plan)
- https://docs.confluent.io/usm/current/get-started.html
- https://docs.confluent.io/usm/current/manage/networking.html
- https://docs.confluent.io/usm/current/manage/sizing.html
- https://docs.confluent.io/cloud/current/usm/register/usm-network.html (checked 2026-12-02)
