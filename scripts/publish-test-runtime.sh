#!/usr/bin/env bash
# Publish an immutable TEST version and verify the two registry copies.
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
auth="$DOCKER_CONFIG/config.json"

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

tags_file="$EVENTS_BUILD_DIR/tags.tsv"
gh api --paginate "repos/$GITHUB_REPOSITORY/tags?per_page=100" --jq '.[] | [.name, .commit.sha] | @tsv' > "$tags_file"
tag=$(python3 scripts/next_test_version.py "$GITHUB_SHA" < "$tags_file")
git_tag="test-$tag"
reserved_revision=$(awk -F '\t' -v tag="$git_tag" '$1 == tag {print $2}' "$tags_file")
if [[ -z "$reserved_revision" ]]; then
  gh api --method POST "repos/$GITHUB_REPOSITORY/git/refs" \
    -f "ref=refs/tags/$git_tag" -f "sha=$GITHUB_SHA" >/dev/null
else
  [[ "$reserved_revision" == "$GITHUB_SHA" ]]
fi

digest() {
  local reference=$1 manifest="$EVENTS_BUILD_DIR/manifest.json" errors="$EVENTS_BUILD_DIR/inspect.err"
  if skopeo inspect --authfile "$auth" --raw "docker://$reference" > "$manifest" 2> "$errors"; then
    printf 'sha256:%s\n' "$(sha256sum "$manifest" | cut -d' ' -f1)"
  elif grep -Eqi 'manifest unknown|name unknown' "$errors"; then
    return 3
  else
    cat "$errors" >&2
    return 1
  fi
}

copy() {
  skopeo copy --authfile "$auth" --all --preserve-digests "docker://$1" "docker://$2"
}

ghcr_version="$ghcr:$tag"
acr_version="$acr:$tag"
tagged_local=false
source_image=
cleanup() {
  if [[ "$tagged_local" == true ]]; then
    docker image rm "$ghcr_version" >/dev/null 2>&1 || true
  fi
  if [[ -n "$source_image" ]]; then
    docker image rm "$source_image" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

checked_id=$(docker image inspect --format '{{.Id}}' "$EVENTS_BUILD_IMAGE")
if source_digest=$(digest "$ghcr_version"); then
  echo "Checking the existing TEST version $tag against the built image."
else
  [[ $? == 3 ]]
  docker tag "$EVENTS_BUILD_IMAGE" "$ghcr_version"
  tagged_local=true
  docker push "$ghcr_version"
  source_digest=$(digest "$ghcr_version")
fi

# Pin only this registry copy operation to the checked manifest. The deployed
# reference stays a version tag. Reject indexes and verify the pulled layers.
source_image="$ghcr@$source_digest"
skopeo inspect --authfile "$auth" --raw "docker://$source_image" |
  jq -e --arg checked "$checked_id" '.schemaVersion == 2 and (.layers | type == "array") and .config.digest == $checked' >/dev/null
docker pull "$source_image"
[[ "$(docker image inspect --format '{{.Id}}' "$source_image")" == "$checked_id" ]]

if acr_digest=$(digest "$acr_version"); then
  [[ "$acr_digest" == "$source_digest" ]]
else
  [[ $? == 3 ]]
  copy "$source_image" "$acr_version"
  [[ "$(digest "$acr_version")" == "$source_digest" ]]
fi
printf 'Published Events TEST %s at %s in GHCR and ACR\n' "$tag" "$GITHUB_SHA" | tee -a "$GITHUB_STEP_SUMMARY"

current=$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)
if [[ "$current" != "$GITHUB_SHA" ]]; then
  echo "A newer main exists; the immutable tag is published and moving aliases stay with main."
  exit 0
fi
copy "$source_image" "$ghcr:latest"
copy "$acr@$source_digest" "$acr:latest"
[[ "$(digest "$ghcr:latest")" == "$source_digest" ]]
[[ "$(digest "$acr:latest")" == "$source_digest" ]]
