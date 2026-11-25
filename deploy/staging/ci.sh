#!/usr/bin/env bash
set -euo pipefail

: "${BACKEND_SHA:?Set BACKEND_SHA to the checked-out backend commit}"
work="$PWD/.staging-build"
frontend_sha=$(cat deploy/staging/frontend.ref)
run_id=$(openssl rand -hex 8)
api_image="slotlock-stg-api:$run_id"
web_image="slotlock-stg-web:$run_id"
ci_name="slotlock-stg-ci-$run_id"
reports="$work/test"

mkdir -p "$reports"
printf '%s\n' "$run_id" > "$work/run-id"
docker build --label "org.opencontainers.image.revision=$BACKEND_SHA" -t "$api_image" .
docker build --label "org.opencontainers.image.revision=$frontend_sha" -t "$web_image" "$work/frontend"

docker network create "$ci_name" >/dev/null
cleanup() {
    docker rm -f "$ci_name" >/dev/null 2>&1 || true
    docker network rm "$ci_name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

ci_password=$(openssl rand -hex 24)
POSTGRES_PASSWORD="$ci_password" docker run -d --rm --name "$ci_name" \
    --network "$ci_name" --network-alias db \
    -e POSTGRES_USER=slotlock_ci -e POSTGRES_DB=slotlock_test -e POSTGRES_PASSWORD \
    postgres:16 >/dev/null

for attempt in {1..30}; do
    if docker exec "$ci_name" pg_isready -h 127.0.0.1 -U slotlock_ci -d slotlock_test >/dev/null; then
        break
    fi
    sleep 2
done
docker exec "$ci_name" pg_isready -h 127.0.0.1 -U slotlock_ci -d slotlock_test >/dev/null

TEST_DATABASE_URL="postgresql+psycopg2://slotlock_ci:$ci_password@db:5432/slotlock_test" \
    docker run --rm --network "$ci_name" --user "$(id -u):$(id -g)" \
        -e TEST_DATABASE_URL -v "$reports:/reports" "$api_image" \
        pytest -p no:cacheprovider --junitxml=/reports/junit.xml

# Use the actual Nginx configuration from the pinned gateway commit.
docker run --rm -v "$work/gateway/conf.d:/etc/nginx/conf.d:ro" nginx:1.27-alpine nginx -t
