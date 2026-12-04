#!/usr/bin/env python3
"""Reconcile Confluent Cloud topics, RBAC role bindings and catalog metadata
against YAML desired state, over the Confluent Cloud REST APIs.

Modes and exit codes:
  plan   read only; prints the changes apply would make.
         Exit 0, or 1 if the plan has errors (for example a partition decrease).
  apply  rebuilds the plan, refuses to start if it has errors, then makes the
         creates and updates. Never deletes. Exit 0, or 1 on any failure; a
         failure part way leaves earlier changes applied and lists them, and a
         re-run continues from the live state.
  drift  read only; exit 2 if there are pending changes, 1 on errors, else 0.
         Warnings (orphans, configs set outside the YAML, topics not yet in the
         catalog) are printed and don't change the exit code.

What it touches:
  Topics            Kafka REST v3   create, add partitions (opt-in), set declared configs
  Service accounts  IAM v2          create only with --with-service-accounts
  Role bindings     IAM v2          create missing
  Tag definitions   Catalog v1      create missing
  Topic tags        Catalog v1      add missing
  Business metadata Catalog v1      create or update declared attributes

What it never does: delete, shrink partitions, change replication factor,
touch a topic that is an active mirror, or touch anything not in the YAML.
Unmanaged topics are reported as orphans.

Credentials come from the environment, never from the YAML:
  CC_CLOUD_API_KEY / CC_CLOUD_API_SECRET       IAM v2 (api.confluent.cloud)
  CC_KAFKA_API_KEY / CC_KAFKA_API_SECRET       Kafka REST v3 (cluster endpoint)
  CC_CATALOG_API_KEY / CC_CATALOG_API_SECRET   Catalog v1 (SR or Stream Catalog endpoint)

Standard library plus PyYAML. Usage:
  reconcile.py plan  --state cc-desired-state/prod
  reconcile.py apply --state cc-desired-state/prod [--with-service-accounts] [--allow-partition-increase]
  reconcile.py drift --state cc-desired-state/prod
"""
import argparse
import base64
import glob
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

import yaml

IAM = os.environ.get("CC_IAM_ENDPOINT", "https://api.confluent.cloud")  # override only for local tests


class Api:
    def __init__(self, base, key_var, secret_var):
        self.base = base.rstrip("/")
        key, secret = os.environ.get(key_var), os.environ.get(secret_var)
        if not key or not secret:
            sys.exit(f"missing {key_var}/{secret_var} in environment")
        self.auth = "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()

    def call(self, method, path, body=None, ok404=False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", self.auth)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if ok404 and e.code == 404:
                return None
            # Never print request bodies or headers: they can carry principals and keys.
            raise ApiError(f"{method} {path} failed: HTTP {e.code} {e.read()[:300]!r}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ApiError(f"{method} {path} failed: {e}")


class ApiError(Exception):
    pass


def check_bulk(result, what):
    """Catalog bulk calls return HTTP 200 with an `error` field on items that failed."""
    failed = [x for x in (result if isinstance(result, list) else []) if isinstance(x, dict) and x.get("error")]
    if failed:
        raise ApiError(f"{what}: {len(failed)} item(s) failed: {failed[0].get('error')}")
    return result


def norm(v):
    """Config and attribute values as Kafka and the catalog return them."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def q(s):
    return urllib.parse.quote(s, safe="")


def load_state(state_dir):
    with open(os.path.join(state_dir, "cluster.yaml")) as f:
        cluster = yaml.safe_load(f)
    platform = {}
    p = os.path.join(state_dir, "platform.yaml")
    if os.path.exists(p):
        with open(p) as f:
            platform = yaml.safe_load(f) or {}
    apps = []
    for path in sorted(glob.glob(os.path.join(state_dir, "apps", "*.yaml"))):
        with open(path) as f:
            doc = yaml.safe_load(f) or {}
        doc["_file"] = path
        apps.append(doc)
    return cluster, platform, apps


class Plan:
    def __init__(self):
        self.changes, self.warnings, self.errors = [], [], []

    def change(self, msg, fn):
        self.changes.append((msg, fn))

    def report(self):
        for m, _ in self.changes:
            print(f"  + {m}")
        for w in self.warnings:
            print(f"  ! {w}")
        for e in self.errors:
            print(f"  x {e}")
        print(f"{len(self.changes)} change(s), {len(self.warnings)} warning(s), {len(self.errors)} error(s)")


def plan_topics(c, kafka, apps, plan, allow_partition_increase):
    cid = c["cluster_id"]
    live = {t["topic_name"]: t for t in kafka.call("GET", f"/kafka/v3/clusters/{cid}/topics").get("data", [])}
    # Treat 404 as "no links" in case a cluster without links answers that way.
    mirrors = (kafka.call("GET", f"/kafka/v3/clusters/{cid}/links/-/mirrors", ok404=True) or {}).get("data", [])
    active_mirrors = {m["mirror_topic_name"] for m in mirrors if m.get("mirror_status") != "STOPPED"}
    desired = {}
    for app in apps:
        for t in app.get("topics", []):
            if t["name"] in desired:
                plan.errors.append(f"topic {t['name']} declared twice ({app['_file']})")
            desired[t["name"]] = t

    for name, t in desired.items():
        if name in active_mirrors:
            # A mirror topic is read-only and its configs sync from the source. KCP owns it until promote.
            plan.warnings.append(f"topic {name} is an active mirror; skipped until promote")
            continue
        configs = {k: norm(v) for k, v in (t.get("configs") or {}).items()}
        if name not in live:
            body = {"topic_name": name, "partitions_count": t["partitions"],
                    "configs": [{"name": k, "value": v} for k, v in configs.items()]}
            plan.change(f"create topic {name} ({t['partitions']} partitions, {len(configs)} configs)",
                        lambda b=body: kafka.call("POST", f"/kafka/v3/clusters/{cid}/topics", b))
            continue
        have = live[name]["partitions_count"]
        if t["partitions"] < have:
            plan.errors.append(f"topic {name}: partitions {have} -> {t['partitions']} is a decrease; Kafka can't do that")
        elif t["partitions"] > have:
            if allow_partition_increase:
                plan.change(f"topic {name}: partitions {have} -> {t['partitions']} (key-to-partition mapping changes)",
                            lambda n=name, p=t["partitions"]: kafka.call(
                                "PATCH", f"/kafka/v3/clusters/{cid}/topics/{q(n)}", {"partitions_count": p}))
            else:
                plan.errors.append(f"topic {name}: partitions {have} -> {t['partitions']} needs --allow-partition-increase")
        live_cfg = {x["name"]: x for x in kafka.call(
            "GET", f"/kafka/v3/clusters/{cid}/topics/{q(name)}/configs").get("data", [])}
        diff = [{"name": k, "value": v} for k, v in configs.items()
                if k not in live_cfg or norm(live_cfg[k].get("value")) != v]
        if diff:
            plan.change(f"topic {name}: set {', '.join(d['name'] + '=' + str(d['value']) for d in diff)}",
                        lambda n=name, d=diff: kafka.call(
                            "POST", f"/kafka/v3/clusters/{cid}/topics/{q(n)}/configs:alter", {"data": d}))
        undeclared = [k for k, x in live_cfg.items()
                      if x.get("source") == "DYNAMIC_TOPIC_CONFIG" and k not in configs]
        if undeclared:
            plan.warnings.append(f"topic {name}: set outside the YAML: {', '.join(sorted(undeclared))}")

    internal = {n for n, t in live.items() if t.get("is_internal") or n.startswith("_")
                or n == "confluent-audit-log-events"}
    for name in sorted(set(live) - set(desired) - internal):
        if name not in active_mirrors:
            plan.warnings.append(f"orphan topic {name}: on the cluster, not in the YAML (not deleted)")


def resolve_principals(c, iam, apps, plan, with_sas):
    """Map 'sa:<display_name>' to 'User:sa-xxxx'. pool-/sa-/u- ids pass through."""
    wanted = {}
    for app in apps:
        for sa in app.get("service_accounts", []):
            desc = sa.get("description", "")
            if sa["name"] in wanted and wanted[sa["name"]] != desc:
                plan.errors.append(f"service account {sa['name']} declared twice with different descriptions")
            wanted.setdefault(sa["name"], desc)
    ids = {}
    for name, desc in sorted(wanted.items()):
        res = iam.call("GET", f"/iam/v2/service-accounts?display_name={q(name)}").get("data", [])
        if len(res) > 1:
            plan.errors.append(f"service account display name {name} matches {len(res)} accounts; resolve by hand")
        elif res:
            ids[name] = res[0]["id"]
        elif with_sas:
            ids[name] = f"<new:{name}>"
            plan.change(f"create service account {name}",
                        lambda n=name, d=desc: ids.__setitem__(n, iam.call(
                            "POST", "/iam/v2/service-accounts", {"display_name": n, "description": d})["id"]))
        else:
            plan.errors.append(f"service account {name} doesn't exist; the platform job creates it (--with-service-accounts)")
    return ids


def crn(c, scope):
    """Build a crn_pattern from a short scope like 'topic=payments.transaction.completed'.
    Prefix scopes ('topic=payments.*') rely on a trailing * meaning PREFIXED in IAM v2
    crn_patterns. Confluent documents prefixes only through the CLI --prefix flag, so
    compare with a binding the CLI creates before using prefixes here."""
    org, env, lkc = c["organization_id"], c["environment_id"], c["cluster_id"]
    root = f"crn://confluent.cloud/organization={org}/environment={env}"
    if scope in ("environment", ""):
        return root
    if scope == "cluster":
        return f"{root}/cloud-cluster={lkc}"
    if scope.startswith("subject="):
        return f"{root}/schema-registry={c['schema_registry_id']}/{scope}"
    return f"{root}/cloud-cluster={lkc}/kafka={lkc}/{scope}"


def plan_role_bindings(c, iam, apps, plan, sa_ids):
    for app in apps:
        for rb in app.get("role_bindings", []):
            p = rb["principal"]
            if p.startswith("sa:"):
                sid = sa_ids.get(p[3:])
                if sid is None:
                    continue  # error already recorded
                principal = f"User:{sid}"
            else:
                principal = p if p.startswith("User:") else f"User:{p}"
            pattern = crn(c, rb["scope"])
            if principal.startswith("User:<new:"):
                plan.change(f"bind {rb['role']} to {p} on {rb['scope']} (after service account create)",
                            lambda r=rb, pat=pattern: iam.call("POST", "/iam/v2/role-bindings", {
                                "principal": f"User:{sa_ids[r['principal'][3:]]}",
                                "role_name": r["role"], "crn_pattern": pat}))
                continue
            found = iam.call("GET", "/iam/v2/role-bindings?principal=" + q(principal)
                             + "&role_name=" + q(rb["role"]) + "&crn_pattern=" + q(pattern)).get("data", [])
            if not any(x.get("crn_pattern") == pattern for x in found):
                body = {"principal": principal, "role_name": rb["role"], "crn_pattern": pattern}
                plan.change(f"bind {rb['role']} to {p} on {rb['scope']}",
                            lambda b=body: iam.call("POST", "/iam/v2/role-bindings", b))


def plan_catalog(c, cat, platform, apps, plan):
    for td in platform.get("tag_definitions", []):
        if cat.call("GET", f"/catalog/v1/types/tagdefs/{q(td['name'])}", ok404=True) is None:
            body = [{"name": td["name"], "description": td.get("description", ""),
                     "entityTypes": td.get("entity_types", ["kafka_topic"])}]
            plan.change(f"create tag definition {td['name']}",
                        lambda b=body: check_bulk(cat.call("POST", "/catalog/v1/types/tagdefs", b), "tag definition"))
    for bd in platform.get("business_metadata_definitions", []):
        if cat.call("GET", f"/catalog/v1/types/businessmetadatadefs/{q(bd['name'])}", ok404=True) is None:
            body = [{"name": bd["name"], "description": bd.get("description", ""), "attributeDefs": [
                {"name": a, "isOptional": True, "cardinality": "SINGLE", "typeName": "string",
                 "options": {"applicableEntityTypes": json.dumps(bd.get("entity_types", ["kafka_topic"]))}}
                for a in bd["attributes"]]}]
            plan.change(f"create business metadata definition {bd['name']}",
                        lambda b=body: check_bulk(cat.call("POST", "/catalog/v1/types/businessmetadatadefs", b), "business metadata definition"))

    sr, lkc = c["schema_registry_id"], c["cluster_id"]
    for app in apps:
        for t in app.get("topics", []):
            qn = f"{sr}:{lkc}:{t['name']}"
            base = f"/catalog/v1/entity/type/kafka_topic/name/{q(qn)}"
            want_tags = t.get("tags", [])
            want_bm = t.get("business_metadata", {})
            if not want_tags and not want_bm:
                continue
            if cat.call("GET", base, ok404=True) is None:
                plan.warnings.append(f"topic {t['name']} not in the catalog yet; tags and metadata apply on a later run")
                continue
            have_tags = {x.get("typeName") for x in (cat.call("GET", base + "/tags", ok404=True) or [])}
            missing = [g for g in want_tags if g not in have_tags]
            if missing:
                body = [{"entityType": "kafka_topic", "entityName": qn, "typeName": g} for g in missing]
                plan.change(f"tag {t['name']} with {', '.join(missing)}",
                            lambda b=body: check_bulk(cat.call("POST", "/catalog/v1/entity/tags", b), "tags"))
            have_bm = {x.get("typeName"): x.get("attributes", {})
                       for x in (cat.call("GET", base + "/businessmetadata", ok404=True) or [])}
            for bm_name, attrs in want_bm.items():
                attrs = {k: norm(v) for k, v in attrs.items()}
                if bm_name not in have_bm:
                    body = [{"entityType": "kafka_topic", "entityName": qn, "typeName": bm_name, "attributes": attrs}]
                    plan.change(f"add {bm_name} metadata to {t['name']}",
                                lambda b=body: check_bulk(cat.call("POST", "/catalog/v1/entity/businessmetadata", b), "business metadata"))
                elif any(norm(have_bm[bm_name].get(k)) != v for k, v in attrs.items()):
                    body = [{"entityType": "kafka_topic", "entityName": qn, "typeName": bm_name, "attributes": attrs}]
                    plan.change(f"update {bm_name} metadata on {t['name']}",
                                lambda b=body: check_bulk(cat.call("PUT", "/catalog/v1/entity/businessmetadata", b), "business metadata"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["plan", "apply", "drift"])
    ap.add_argument("--state", required=True, help="desired-state directory for one cluster")
    ap.add_argument("--with-service-accounts", action="store_true", help="create missing service accounts (platform job only)")
    ap.add_argument("--allow-partition-increase", action="store_true")
    ap.add_argument("--skip", nargs="*", default=[], choices=["topics", "rbac", "catalog"])
    a = ap.parse_args()

    c, platform, apps = load_state(a.state)
    plan = Plan()
    try:
        build(a, c, platform, apps, plan)
    except ApiError as e:
        sys.exit(f"plan failed, nothing written: {e}")

    print(f"{a.mode}: {a.state}")
    plan.report()
    if plan.errors:
        sys.exit(1)
    if a.mode == "drift":
        sys.exit(2 if plan.changes else 0)
    if a.mode == "apply":
        done = []
        for msg, fn in plan.changes:
            try:
                fn()
            except ApiError as e:
                print(f"  FAILED: {msg}: {e}")
                print(f"{len(done)} change(s) applied before the failure; re-run apply to continue")
                sys.exit(1)
            done.append(msg)
            print(f"  done: {msg}")


def build(a, c, platform, apps, plan):
    if "topics" not in a.skip:
        kafka = Api(c["rest_endpoint"], "CC_KAFKA_API_KEY", "CC_KAFKA_API_SECRET")
        plan_topics(c, kafka, apps, plan, a.allow_partition_increase)
    if "rbac" not in a.skip:
        iam = Api(IAM, "CC_CLOUD_API_KEY", "CC_CLOUD_API_SECRET")
        sa_ids = resolve_principals(c, iam, apps, plan, a.with_service_accounts)
        plan_role_bindings(c, iam, apps, plan, sa_ids)
    if "catalog" not in a.skip:
        cat = Api(c["catalog_endpoint"], "CC_CATALOG_API_KEY", "CC_CATALOG_API_SECRET")
        plan_catalog(c, cat, platform, apps, plan)


if __name__ == "__main__":
    main()
