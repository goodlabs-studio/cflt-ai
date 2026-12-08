---
title: KCP Bastion Host Setup
subtitle: Stand up a disposable, pre-installed bastion host with KCP (Copy Paste)
audience: Platform / infra engineers who need quick jump-host access into a private VPC
validated: 2026-12-02 against KCP v0.11.1 docs (command-reference/iac/bastion-host/generate, source-compatibility) and the v0.10.0 release notes
confidence: medium
related-canon: wiki/patterns/kcp-msk-migration-bastion-host.md
---

# KCP Bastion Host Setup

**Purpose:** Stand up a disposable EC2 bastion inside a target VPC in minutes, using KCP
(Copy Paste) to generate the Terraform. KCP's docs say the instance comes with the latest `kcp`
binary pre-installed.

---

## 0. Install the KCP CLI

Run this wherever you'll launch `kcp iac bastion-host generate` from: your laptop, or an existing jump host
already inside the target VPC (two-hop pattern, see below).

```bash
curl -fsSL https://raw.githubusercontent.com/confluentinc/kcp/main/install.sh | sh
kcp version
```

Pin a specific version instead of latest if you want reproducibility:

```bash
curl -fsSL https://raw.githubusercontent.com/confluentinc/kcp/main/install.sh | KCP_VERSION=v0.11.1 sh
```

Per KCP's own README: don't build from source for normal use. Use released binaries only (source
builds carry untested breaking changes).

## 1. Provision the bastion via KCP

```bash
kcp iac bastion-host generate \
  --region <region> \
  --vpc-id <vpc-id> \
  --bastion-host-cidr 10.0.255.0/24 \
  --existing-internet-gateway \
  --output-dir bastion_host

cd bastion_host && terraform init && terraform apply
terraform output   # find the bastion's public IP output; KCP's docs don't name it
```

This provisions an Amazon Linux 2023 EC2 with the `kcp` binary pre-installed. KCP's docs don't
list any other tools. Check for Terraform, the Confluent CLI and the Kafka CLI on the host
(`terraform version`, `confluent version`, `kafka-topics --version`) and install what's missing.

Pass `--existing-internet-gateway` when the VPC already has an Internet Gateway. Without it KCP
creates a new one (default: false), and AWS allows only one Internet Gateway attached per VPC, so
expect the apply to fail. `--security-group-ids <existing-sg-id>` takes existing security groups;
KCP's docs don't say whether it then skips creating its own, so check the plan before applying.

Per the v0.11.1 command reference, the generated Terraform creates the EC2 instance in a public
subnet, a security group, a key pair (`migration-ssh-key`), a route table, and a new Internet
Gateway unless `--existing-internet-gateway` is passed (default: false). The command itself only
writes files; whoever runs `terraform apply` needs the EC2 permissions listed on that page.
KCP v0.10.0 renamed `kcp create-asset` to `kcp iac` with noun-verb sub-commands, so older notes
that say `kcp create-asset bastion-host` mean this command. Confluent's own KCP page still shows
`create-asset`. Check flags with `kcp iac bastion-host generate --help` rather than reusing old ones.

**Source on-prem (Confluent Platform or self-managed Kafka)?** This bastion is for AWS-hosted
sources. For an on-prem CP cluster, install KCP on a host inside the data center that reaches the
CP brokers, CP MDS REST and the Confluent Cloud endpoints, and scan with
`kcp scan clusters --source-type apache-kafka --credentials-file apache-kafka-credentials.yaml`.
`kcp discover` is MSK-only. See the CP to CC runbook in this folder for the link and cutover.

### Two-hop pattern (jump host already exists)

If a jump host already exists in the target VPC, install the `kcp` binary there first (step 0),
then run `kcp iac bastion-host generate` **from** that jump host to get a clean, dedicated,
pre-installed migration EC2 instead of hand-installing Terraform/Confluent CLI/Kafka CLI onto
the existing host directly. SSH to the new bastion happens from the jump host, so port 22 never
needs to be opened externally.

## 2. Access rules: pick one

### A. Plain SSH, scoped to your IP
- VPC has an Internet Gateway attached
- Bastion's subnet route table: `0.0.0.0/0 → igw-xxxxx`
- Bastion has a public IP (check the generated subnet and instance in the plan; KCP's docs don't say it auto-assigns one)
- Security group inbound: TCP 22 from `<your-ip>/32` only, never `0.0.0.0/0`
- Custom NACL, if one's attached to the subnet: inbound allow 22 from your IP, outbound allow
  ephemeral ports 1024–65535 back to your IP

### B. EC2 Instance Connect
- Security group inbound: TCP 22 scoped to the AWS EC2 Instance Connect IP range for your
  region (published in `ip-ranges.amazonaws.com`). KCP's docs don't describe the rules its
  generated security group uses; read them in the plan before applying
- Connect:
  ```bash
  aws ec2-instance-connect ssh --instance-id <instance-id> --region <region>
  ```
  or the **Connect** button in the EC2 console
- Needs: instance has a public IP; your IAM principal has
  `ec2-instance-connect:SendSSHPublicKey` + `ec2:DescribeInstances`

### C. SSM Session Manager: no inbound port at all
- No security group inbound rule needed whatsoever
- Attach `AmazonSSMManagedInstanceCore` to the bastion's instance profile (KCP never attaches an
  IAM role for you; manual step regardless of access method)
- SSM Agent is pre-installed on the Amazon Linux 2023 AMI KCP uses
- Security group only needs **outbound** 443 (to the regional SSM endpoints; works over an
  existing NAT/IGW route, or SSM VPC interface endpoints if the subnet has no internet route at
  all)
- Connect:
  ```bash
  aws ssm start-session --target <instance-id> --region <region>
  ```

Recommended default: **C**. It doesn't depend on the subnet having a public IP or any open
inbound port, at the cost of one IAM role attachment.

## 3. Cleanup

- Detach/delete the IAM role + instance profile attached in step 2
- `terraform destroy` in `bastion_host/`

## Caveats

- KCP's docs list no IAM role or instance profile for the bastion, and the apply permissions
  they list include no `iam:` actions. Plan on attaching any role yourself before running
  commands that need AWS permissions from the host.
- If you attach a role for migration work, scope it to what the migration commands need. Don't
  start from a broad managed policy.
- Pass `--existing-internet-gateway` whenever the VPC already has an Internet Gateway.

## Related

- [wiki/patterns/kcp-msk-migration-bastion-host.md](../../../wiki/patterns/kcp-msk-migration-bastion-host.md):
  full KCP bastion-host pattern, IAM policy tiers, and the broader MSK migration pipeline this
  bastion feeds into when used for migration rather than standalone access
