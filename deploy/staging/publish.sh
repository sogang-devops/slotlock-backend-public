#!/usr/bin/env bash
set -euo pipefail

: "${STG_REGISTRY:?Set STG_REGISTRY to the deploy-node-1 registry host:port}"
: "${BACKEND_SHA:?Set BACKEND_SHA to the checked-out backend commit}"
: "${REGISTRY_USER:?Set the registry push username}"
: "${REGISTRY_PASSWORD:?Set the registry push password}"
if [[ ! $STG_REGISTRY =~ ^[a-zA-Z0-9.-]+:[0-9]+$ ]]; then
    echo "STG_REGISTRY must be host:port." >&2
    exit 1
fi

frontend_sha=$(cat deploy/staging/frontend.ref)
gateway_sha=$(cat deploy/staging/gateway.ref)
run_id=$(cat .staging-build/run-id)
bundle=.staging-build/bundle
mkdir -p "$bundle/conf.d"
cp deploy/staging/{app.compose.yml,deploy.sh} "$bundle/"
cp .staging-build/gateway/conf.d/*.conf "$bundle/conf.d/"

DOCKER_CONFIG=$(mktemp -d)
export DOCKER_CONFIG
trap 'rm -rf "$DOCKER_CONFIG"' EXIT
printf '%s' "$REGISTRY_PASSWORD" | docker login "$STG_REGISTRY" --username "$REGISTRY_USER" --password-stdin

push_image() {
    local source=$1 repository=$2 revision=$3 tag push_log digest
    tag="$repository:$revision-$run_id"
    docker tag "$source" "$tag"
    push_log=$(docker push "$tag")
    printf '%s\n' "$push_log" >&2
    digest=$(awk '$2 == "digest:" {print $3}' <<<"$push_log")
    if [[ ! $digest =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Registry digest unavailable for $tag." >&2
        return 1
    fi
    docker image rm "$tag" >/dev/null
    printf '%s@%s\n' "$repository" "$digest"
}

api_image=$(push_image "slotlock-stg-api:$run_id" "$STG_REGISTRY/slotlock/stg-api" "$BACKEND_SHA")
web_image=$(push_image "slotlock-stg-web:$run_id" "$STG_REGISTRY/slotlock/stg-web" "$frontend_sha")
printf 'API_IMAGE=%s\nWEB_IMAGE=%s\nBACKEND_SHA=%s\nFRONTEND_SHA=%s\nGATEWAY_SHA=%s\n' \
    "$api_image" "$web_image" "$BACKEND_SHA" "$frontend_sha" "$gateway_sha" > "$bundle/release.env"
