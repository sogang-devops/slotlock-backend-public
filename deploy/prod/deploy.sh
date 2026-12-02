#!/usr/bin/env bash
# PROD(deploy-node-4) Blue/Green 배포.
# 사용: bash <release>/deploy.sh <root> <candidate>
#
#  1. 대기 색에 candidate의 api·web·gateway를 띄운다. 활성 색은 그동안 계속 서비스한다.
#  2. 대기 색 gateway(127.0.0.1:8081 또는 8082)로 스모크 테스트를 한다. 실패하면 대기 색만 내린다.
#  3. edge Nginx의 upstream을 대기 색으로 바꾸고 reload 한다 (무중단 전환).
#  4. 노쇼 워커를 새 색으로 옮긴다. 두 색에서 동시에 돌지 않게 한다.
#  5. 직전 색의 api·web·gateway는 관찰 구간 동안 켜 둔다 → observe.sh, finalize.sh
#
# 최초 1회(edge가 아직 없을 때)는 구 단일 구성(slotlock-prod-app)을 멈추고 edge를 올리므로
# 몇 초간 응답이 끊길 수 있다. 이후 배포부터는 무중단이다.
#
# SKIP_MIGRATION=1 이면 Alembic을 건너뛴다. rollback.sh가 직전 릴리스를 다시 올릴 때 사용한다.
set -euo pipefail

root=${1:?Set the prod root directory}
candidate=${2:?Set the candidate release directory}
candidate=$(cd "$candidate" && pwd -P)

# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

export APP_ENV_FILE="$root/app.env"
test -r "$APP_ENV_FILE"
test -r "$candidate/release.env"
test -d "$candidate/conf.d"

exec 9>"$root/.deploy.lock"
flock -w 180 9

active=$(active_color)
target=$(other_color "$active")
active_release=$(readlink -f "$root/current" || true)
echo "활성 색: $active / 배포할 색: $target / 릴리스: $(basename "$candidate")"

ensure_edge_network
install_edge_files

color_compose "$target" "$candidate" config --quiet
color_compose "$target" "$candidate" pull
# Check the Redis link and run the forward migration before starting the new color.
color_compose "$target" "$candidate" run --rm --no-deps -T api python -c '
from redis import Redis
from app.config import get_settings

assert Redis.from_url(get_settings().redis_url, socket_timeout=3).ping()
'
if [[ ${SKIP_MIGRATION:-0} == 1 ]]; then
    echo "SKIP_MIGRATION=1: Alembic을 건너뜁니다."
else
    # 활성 색이 같은 DB를 쓰는 중이므로 직전 앱과 호환되는(확장만 하는) 마이그레이션이어야 한다.
    color_compose "$target" "$candidate" run --rm --no-deps -T api alembic upgrade head
fi

# ── 1~2단계: 대기 색 기동과 검증. 실패해도 활성 색은 건드리지 않는다.
phase=prepare
legacy_stopped=0

on_exit() {
    local status=$?
    if ((status == 0)); then
        return
    fi
    echo "배포 실패 (단계: $phase)." >&2
    case $phase in
        prepare)
            echo "활성 색($active)은 그대로 서비스 중입니다. $target 을 내립니다." >&2
            ;;
        switch)
            if [[ $active != none ]]; then
                echo "트래픽을 $active 로 되돌립니다." >&2
                switch_to "$active" || echo "edge 되돌리기 실패. 수동 확인이 필요합니다." >&2
                stop_worker "$target" || true
                if [[ -n $active_release ]]; then
                    start_worker "$active" "$active_release" || echo "$active 워커 재시작 실패." >&2
                fi
            elif ((legacy_stopped)); then
                echo "edge 기동 실패. 구 단일 구성($LEGACY_PROJECT)을 다시 시작합니다." >&2
                edge_compose down || true
                # shellcheck disable=SC2046
                docker start $(docker ps -aq --filter "label=com.docker.compose.project=$LEGACY_PROJECT") >/dev/null ||
                    echo "구 구성 재시작 실패. 수동 확인이 필요합니다." >&2
            fi
            ;;
    esac
    color_compose "$target" "$candidate" down --remove-orphans || true
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# 지난 배포에서 남은 워커가 대기 색에 있으면 지운다.
color_compose "$target" "$candidate" rm -sf no-show-worker end-reminder-worker >/dev/null 2>&1 || true
color_compose "$target" "$candidate" up -d --no-build --remove-orphans api web gateway
smoke_color "$target" "$candidate"

# ── 3단계: 트래픽 전환
phase=switch
if edge_running; then
    switch_to "$target"
else
    echo "edge가 없습니다. 최초 전환을 진행합니다." >&2
    write_active_conf "$target"
    if [[ -n $(project_containers "$LEGACY_PROJECT") ]]; then
        echo "구 단일 구성($LEGACY_PROJECT)을 멈춥니다. 몇 초간 응답이 끊길 수 있습니다." >&2
        stop_project "$LEGACY_PROJECT"
        legacy_stopped=1
    fi
    edge_compose up -d
    wait_edge_color "$target"
fi

# ── 4단계: 노쇼 워커 이동
if [[ $active != none ]]; then
    stop_worker "$active"
fi
start_worker "$target" "$candidate"

# edge를 거친 최종 확인
url=$(edge_url)
curl -fsS --max-time 3 "$url/health" | grep -q '"service":"slotlock"'

# ── 상태 기록
link_to "$candidate" "$root/$target"
if [[ -n $active_release && $active_release != "$candidate" ]]; then
    link_to "$active_release" "$root/previous"
fi
link_to "$candidate" "$root/current"
set_active_color "$target"
trap - EXIT INT TERM

echo "전환 완료: $active → $target ($(basename "$candidate"))."
if [[ $active != none ]]; then
    echo "$active 의 api·web·gateway는 관찰 구간 동안 켜 둡니다. 관찰 후 finalize.sh로 정리하세요."
fi
