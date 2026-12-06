#!/usr/bin/env bash
# 전환 직후 관찰 구간. 활성 색이 정상인지 일정 시간 지켜보고, 기준을 넘으면 실패(exit 1)로 끝난다.
# 사용: bash "$root/current/observe.sh" <root> [분=10] [검사 간격(초)=15]
#
# 롤백 기준 (하나라도 해당하면 실패)
#  - edge를 거친 /health가 3번 연속 실패
#  - 활성 색 api·web·gateway·no-show-worker·end-reminder-worker 중 하나가 멈추거나 재시작됨
#  - edge 접근 로그 기준 5xx 비율이 1% 초과 (요청이 MIN_REQUESTS건 이상일 때만 판단)
# 실패 시 롤백은 호출한 쪽(Jenkins)이 rollback.sh로 한다.
set -euo pipefail

root=${1:?Set the prod root directory}
minutes=${2:-10}
interval=${3:-15}
MIN_REQUESTS=${MIN_REQUESTS:-20}
MAX_5XX_PERCENT=${MAX_5XX_PERCENT:-1}

# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
export APP_ENV_FILE="$root/app.env"

color=$(active_color)
if [[ $color == none ]]; then
    echo "활성 색이 없습니다." >&2
    exit 1
fi

url=$(edge_url)
edge_id=$(project_containers "$EDGE_PROJECT" edge)
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
services=(api web gateway no-show-worker end-reminder-worker)
declare -A restarts0
for service in "${services[@]}"; do
    restarts0[$service]=$(container_restarts "$color" "$service")
    if [[ ${restarts0[$service]} == missing ]]; then
        echo "$color/$service 컨테이너가 실행 중이 아닙니다." >&2
        exit 1
    fi
done

# edge 로그 형식: '$status $request_time ... "$http_user_agent"' (edge/edge.conf의 slotlock_edge)
# 관찰 스크립트 자신의 요청(User-Agent: slotlock-observe)은 제외한다.
count_requests() {
    docker logs --since "$since" "$edge_id" 2>/dev/null |
        awk '$1 ~ /^[1-5][0-9][0-9]$/ && $0 !~ /slotlock-observe/ {
                total++
                if ($1 >= 500) errors++
            }
            END { print total + 0, errors + 0 }'
}

echo "관찰 시작: 활성 색 $color, ${minutes}분, ${interval}초 간격"
end=$((SECONDS + minutes * 60))
health_failures=0
while ((SECONDS < end)); do
    if curl -fsS --max-time 3 -A slotlock-observe "$url/health" | grep -q '"service":"slotlock"'; then
        health_failures=0
    else
        health_failures=$((health_failures + 1))
        echo "헬스체크 실패 ($health_failures/3)" >&2
        if ((health_failures >= 3)); then
            echo "롤백 기준 초과: /health 3회 연속 실패" >&2
            exit 1
        fi
    fi

    for service in "${services[@]}"; do
        now=$(container_restarts "$color" "$service")
        if [[ $now == missing ]]; then
            echo "롤백 기준 초과: $color/$service 컨테이너가 멈췄습니다." >&2
            exit 1
        fi
        if ((now > ${restarts0[$service]})); then
            echo "롤백 기준 초과: $color/$service 컨테이너가 재시작됐습니다 (${restarts0[$service]} → $now)." >&2
            exit 1
        fi
    done

    read -r total errors < <(count_requests)
    if ((total >= MIN_REQUESTS && errors * 100 > total * MAX_5XX_PERCENT)); then
        echo "롤백 기준 초과: 5xx $errors/$total 건 (기준 ${MAX_5XX_PERCENT}%)" >&2
        exit 1
    fi

    remaining=$(((end - SECONDS + 59) / 60))
    echo "정상: 요청 $total 건, 5xx $errors 건, 남은 시간 약 ${remaining}분"
    sleep "$interval"
done

read -r total errors < <(count_requests)
echo "관찰 완료: $color 정상 (요청 $total 건, 5xx $errors 건)."
