#!/usr/bin/env bash
# Publish the Events runtime from the checked build.
set -euo pipefail

ghcr=ghcr.io/hyperme-sh/controlplane-events/runtime-test
: "${ACR_NAME:?}"
[[ "$ACR_NAME" =~ ^[a-z0-9]{5,50}$ ]]
acr_server="${ACR_NAME}.azurecr.io"
acr="$acr_server/controlplane-events"
command -v skopeo >/dev/null
export DOCKER_CONFIG="$EVENTS_BUILD_DIR/docker"
export AZURE_CONFIG_DIR="$EVENTS_BUILD_DIR/azure"
mkdir -m 700 -- "$DOCKER_CONFIG" "$AZURE_CONFIG_DIR"


oidc_token=$(curl --disable --fail --silent --show-error \
  --header "Authorization: Bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
  "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=api%3A%2F%2FAzureADTokenExchange" | jq -er '.value | strings')
printf '::add-mask::%s\n' "$oidc_token"
az login --service-principal --username "$AZURE_CLIENT_ID" --tenant "$AZURE_TENANT_ID" \
  --federated-token "$oidc_token" --allow-no-subscriptions --output none
unset oidc_token
refresh_token=$(az account get-access-token --resource https://containerregistry.azure.net --query accessToken -o tsv |
  tr -d '\r\n' | curl --disable -fsS --max-time 30 "https://$acr_server/oauth2/exchange" \
    --data 'grant_type=access_token' --data-urlencode "tenant=$AZURE_TENANT_ID" \
    --data-urlencode "service=$acr_server" --data-urlencode 'access_token@-' | jq -er .refresh_token)
printf '%s' "$refresh_token" |
  docker login "$acr_server" --username 00000000-0000-0000-0000-000000000000 --password-stdin
unset refresh_token
printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin

python3 scripts/publish_runtime.py
