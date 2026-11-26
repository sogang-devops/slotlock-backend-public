#!/usr/bin/env bash
# PROD(deploy-node-4) 배포 스크립트. deploy/staging/deploy.sh와 같은 흐름이고 다음만 다르다.
#  - compose 프로젝트 이름: slotlock-prod-app
#  - 배포 성공 시 직전 릴리스를 $root/previous 링크로 남긴다 (롤백에 사용)
# 사용: bash <release>/deploy.sh <root> <release>
#  - 배포: candidate = 새로 올린 릴리스 폴더
#  - 롤백: candidate = $root/previous 가 가리키는 폴더
set -euo pipefail

root=${1:?Set the prod root directory}
candidate=${2:?Set the candidate release directory}
export APP_ENV_FILE="$root/app.env"
test -r "$APP_ENV_FILE"

exec 9>"$root/.deploy.lock"
flock -w 180 9

compose() {
    local release=$1
    shift
    docker compose -p slotlock-prod-app --env-file "$APP_ENV_FILE" \
        --env-file "$release/release.env" -f "$release/app.compose.yml" "$@"
}

smoke() {
    local release=$1 address port
    address=$(compose "$release" port gateway 80) || return 1
    port=${address##*:}
    local host=${address%:*}
    if [[ $host == 0.0.0.0 ]]; then
        host=127.0.0.1
    fi
    local url="http://$host:$port"
    for attempt in {1..25}; do
        if curl -fsS --max-time 3 "$url/health" | grep -q '"service":"slotlock"' &&
            curl -fsS --max-time 3 "$url/" | grep -q 'id="root"' &&
            [[ $(curl -sS --max-time 3 -o /dev/null -w '%{http_code}' \
                -H "Authorization: Bearer $(openssl rand -hex 16)" "$url/api/auth/me") == 401 ]]; then
            compose "$release" ps --status running --services | grep -qx no-show-worker || return 1
            # A cache failure alone may still leave /health green.
            compose "$release" exec -T api python -c '
from sqlalchemy import text
from redis import Redis
from app.config import get_settings
from app.database import engine

with engine.connect() as conn:
    conn.execute(text("SELECT 1"))
assert Redis.from_url(get_settings().redis_url, socket_timeout=3).ping()
' || return 1
            return 0
        fi
        sleep 2
    done
    return 1
}

previous=$(readlink "$root/current" || true)
compose "$candidate" config --quiet
compose "$candidate" pull
# Check the Redis link and run the forward migration before replacing the app.
compose "$candidate" run --rm --no-deps -T api python -c '
from redis import Redis
from app.config import get_settings

assert Redis.from_url(get_settings().redis_url, socket_timeout=3).ping()
'
compose "$candidate" run --rm --no-deps -T api alembic upgrade head

restore_previous() {
    echo "Production deployment failed after starting the release." >&2
    if [[ -z $previous ]]; then
        compose "$candidate" down
        return
    fi

    if compose "$previous" up -d --no-build --remove-orphans && smoke "$previous"; then
        echo "Previous production application restored; database schema was preserved." >&2
    else
        echo "Previous release did not pass smoke checks." >&2
    fi
}

trap 'status=$?; if (( status != 0 )); then restore_previous; fi' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

compose "$candidate" up -d --no-build --remove-orphans
smoke "$candidate"

next_link="$root/.current.$(basename "$candidate")"
ln -s "$candidate" "$next_link"
mv -Tf "$next_link" "$root/current"

# 직전 릴리스를 기록해 두면 Jenkins rollback이 이 폴더로 deploy.sh를 다시 실행한다.
if [[ -n $previous && $previous != "$candidate" ]]; then
    prev_link="$root/.previous.$(basename "$candidate")"
    ln -sfn "$previous" "$prev_link"
    mv -Tf "$prev_link" "$root/previous"
fi
trap - EXIT INT TERM

echo "Production smoke checks passed for $(basename "$candidate")."
