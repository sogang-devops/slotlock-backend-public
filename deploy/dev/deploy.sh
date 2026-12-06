#!/usr/bin/env bash
set -euo pipefail

compose() {
    docker compose -p "$COMPOSE_PROJECT" "$@"
}

health() {
    curl --fail --silent --show-error --max-time 3 http://localhost:8000/health >/dev/null
}

running_image() {
    local id
    id=$(compose ps --status running -q "$1") || return 1
    [[ -n $id ]] || return 1
    docker inspect -f '{{.Image}}' "$id"
}

smoke() {
    local expected=$1
    for attempt in {1..10}; do
        if health && [[ $(running_image api) == "$expected" && $(running_image no-show-worker) == "$expected" &&
            $(running_image end-reminder-worker) == "$expected" ]]; then
            return 0
        fi
        sleep 3
    done
    return 1
}

image_head() {
    local heads
    heads=$(timeout 15 docker run --rm --network none --entrypoint alembic "$1" heads) || return 1
    [[ $heads =~ ^([[:alnum:]_]+)[[:space:]]\(head\)$ ]] || return 1
    printf '%s\n' "${BASH_REMATCH[1]}"
}

dependencies_ready() {
    timeout 5 docker compose -p "$COMPOSE_PROJECT" exec -T db pg_isready -q &&
        [[ $(timeout 5 docker compose -p "$COMPOSE_PROJECT" exec -T redis redis-cli ping) == PONG ]]
}

deploy_backend() {
    local previous='' candidate old_head new_head
    candidate=$(docker image inspect -f '{{.Id}}' "$IMAGE")
    if health && previous=$(running_image api) && [[ $(running_image no-show-worker) == "$previous" ]]; then
        if [[ $previous != "$candidate" ]]; then
            docker image tag "$previous" slotlock-backend-api:previous
        fi
    else
        previous=''
    fi

    compose --profile aiops up -d --no-build --pull missing || return 1
    if [[ ${ROLLBACK_EXPERIMENT:-none} == controlled_health_failure ]]; then
        echo "Controlled smoke failure: candidate was started; probe result is forced to fail." >&2
    elif smoke "$candidate"; then
        echo 'DEV deployment smoke checks passed.'
        return 0
    fi

    echo 'DEV post-deployment smoke checks failed.' >&2
    if ! dependencies_ready; then
        echo 'PostgreSQL or Redis probe failed; rollback skipped.' >&2
        return 223
    fi
    if [[ -z $previous || $previous == "$candidate" ]]; then
        echo 'No distinct healthy previous API/worker image; rollback skipped.' >&2
        return 222
    fi
    if ! old_head=$(image_head "$previous") || ! new_head=$(image_head "$candidate") || [[ $old_head != "$new_head" ]]; then
        echo 'Migration heads do not match or could not be verified; rollback skipped.' >&2
        return 224
    fi
    if docker image tag "$previous" "$IMAGE" &&
        compose up -d --no-build --no-deps --pull never api no-show-worker end-reminder-worker &&
        smoke "$previous"; then
        echo 'DEV previous API and worker restored; smoke checks passed.'
        return 220
    fi
    echo 'DEV rollback verification failed; no retry.' >&2
    return 221
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    deploy_backend
fi
