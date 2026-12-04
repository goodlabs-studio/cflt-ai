#!/usr/bin/env bash
# Renders config/usm-agent/*.rendered from .env (placeholders only). Refuses non-.invalid hosts (safety rule).
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
case "$FRONTDOOR_URL" in *.invalid) ;; *) echo "REFUSING: FRONTDOOR_URL must end in .invalid in this sandbox" >&2; exit 1;; esac
mkdir -p .rendered
sed -e "s|__ENVIRONMENT_ID__|$ENVIRONMENT_ID|" -e "s|__FRONTDOOR_URL__|$FRONTDOOR_URL|" \
  config/usm-agent/usm-agent.properties > .rendered/usm-agent.properties
b64=$(printf '%s:%s' "$CCLOUD_API_KEY" "$CCLOUD_API_SECRET" | base64)
cat > .rendered/ccloud_credential.yaml <<YAML
resources:
  - "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret"
    name: credential
    generic_secret:
      secret:
        inline_string: "Basic $b64"
YAML
chmod 644 .rendered/*
