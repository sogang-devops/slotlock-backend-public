#!/usr/bin/env bash
# 관찰 구간이 끝난 뒤 대기 색(직전 버전)의 컨테이너를 멈춘다.
# 사용: bash "$root/current/finalize.sh" <root>
#
# 컨테이너는 지우지 않고 멈추기만 한다. 이후 rollback.sh를 실행하면 같은 릴리스로 다시 띄운다.
set -euo pipefail

root=${1:?Set the prod root directory}

# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
export APP_ENV_FILE="$root/app.env"

exec 9>"$root/.deploy.lock"
flock -w 180 9

active=$(active_color)
if [[ $active == none ]]; then
    echo "활성 색이 없습니다." >&2
    exit 1
fi
idle=$(other_color "$active")

# 활성 색이 정상일 때만 대기 색을 내린다.
for service in api web gateway no-show-worker end-reminder-worker; do
    if [[ -z $(project_containers "slotlock-prod-$active" "$service") ]]; then
        echo "활성 색 $active/$service 가 실행 중이 아니므로 $idle 을 그대로 둡니다." >&2
        exit 1
    fi
done
wait_edge_color "$active"

stop_project "slotlock-prod-$idle"
echo "$idle 컨테이너를 멈췄습니다. 활성 색: $active ($(basename "$(readlink -f "$root/current")"))"

# Blue/Green 전환 전에 쓰던 단일 구성이 남아 있으면 함께 정리 대상임을 알린다.
if [[ -n $(docker ps -aq --filter "label=com.docker.compose.project=$LEGACY_PROJECT") ]]; then
    echo "참고: 구 단일 구성($LEGACY_PROJECT) 컨테이너가 멈춘 채 남아 있습니다." \
        "안정화되면 'docker compose -p $LEGACY_PROJECT down'으로 지우세요."
fi
