# shellcheck shell=bash
# PROD(deploy-node-4) Blue/Green 공통 함수. deploy.sh, rollback.sh, observe.sh, finalize.sh가 source 한다.
#
# deploy-node-4 디렉터리 구조 ($root = ~/slotlock-prod)
#   app.env                  비공개 런타임 설정 (DB/Redis URL, SECRET_KEY, PROD_HTTP_BIND/PORT)
#   releases/release.XXXX/   Jenkins가 올린 번들 (release.env, conf.d/, 이 스크립트들)
#   current, previous        현재 / 직전 릴리스 링크
#   blue, green              각 색에 마지막으로 올라간 릴리스 링크
#   active_color             지금 트래픽을 받는 색 (blue | green)
#   edge/                    항상 떠 있는 진입 Nginx (edge.compose.yml, conf.d/, active/active.conf)
#
# 컨테이너 구성
#   slotlock-prod-edge       edge Nginx. 외부 포트(PROD_HTTP_BIND:PROD_HTTP_PORT)를 잡고 활성 색으로 프록시
#   slotlock-prod-blue       gateway(127.0.0.1:8081) + api + web + no-show-worker + end-reminder-worker
#   slotlock-prod-green      gateway(127.0.0.1:8082) + api + web + no-show-worker + end-reminder-worker
#   노쇼 워커는 활성 색에서만 실행한다 (두 색에서 동시에 DB를 갱신하지 않도록).

set -euo pipefail

LIB_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
EDGE_PROJECT=slotlock-prod-edge
EDGE_NETWORK=slotlock-prod-edge
LEGACY_PROJECT=slotlock-prod-app

color_port() {
    case $1 in
        blue) echo 8081 ;;
        green) echo 8082 ;;
        *) return 1 ;;
    esac
}

# 활성 색의 반대편. 아직 활성 색이 없으면(none) blue부터 시작한다.
other_color() {
    case $1 in
        blue) echo green ;;
        *) echo blue ;;
    esac
}

active_color() {
    cat "$root/active_color" 2>/dev/null || echo none
}

set_active_color() {
    local tmp
    tmp=$(mktemp "$root/.active_color.XXXXXX")
    echo "$1" >"$tmp"
    chmod 644 "$tmp"
    mv -f "$tmp" "$root/active_color"
}

# 원자적으로 심볼릭 링크를 교체한다.
link_to() {
    local target=$1 link=$2 tmp
    tmp="$(dirname "$link")/.$(basename "$link").$$"
    ln -sfn "$target" "$tmp"
    mv -Tf "$tmp" "$link"
}

# 색상별 앱 compose.
# compose 파일은 이 번들 것을, release.env와 conf.d는 대상 릴리스 것을 쓴다.
# 그래서 직전 릴리스가 Blue/Green 이전의 구 번들이어도 같은 방식으로 다시 띄울 수 있다.
color_compose() {
    local color=$1 release=$2 port
    shift 2
    port=$(color_port "$color")
    COLOR=$color COLOR_HTTP_PORT=$port GATEWAY_CONF_DIR="$release/conf.d" \
        docker compose -p "slotlock-prod-$color" --env-file "$APP_ENV_FILE" \
        --env-file "$release/release.env" -f "$LIB_DIR/app.compose.yml" "$@"
}

edge_compose() {
    docker compose -p "$EDGE_PROJECT" --env-file "$APP_ENV_FILE" \
        -f "$root/edge/edge.compose.yml" "$@"
}

# compose 라벨로 컨테이너를 찾는다. compose 파일 없이도 멈추거나 셀 수 있게.
project_containers() {
    local project=$1 service=${2:-}
    local filters=(--filter "label=com.docker.compose.project=$project")
    if [[ -n $service ]]; then
        filters+=(--filter "label=com.docker.compose.service=$service")
    fi
    docker ps -q "${filters[@]}"
}

stop_project() {
    local ids
    ids=$(project_containers "$@")
    if [[ -n $ids ]]; then
        # shellcheck disable=SC2086
        docker stop $ids >/dev/null
    fi
}

edge_running() {
    [[ -n $(project_containers "$EDGE_PROJECT" edge 2>/dev/null) ]]
}

ensure_edge_network() {
    docker network inspect "$EDGE_NETWORK" >/dev/null 2>&1 ||
        docker network create "$EDGE_NETWORK" >/dev/null
}

# 번들의 edge 설정을 $root/edge에 설치한다. 바뀐 경우 직전 파일을 .bak으로 남긴다.
install_edge_files() {
    install -d -m 755 "$root/edge" "$root/edge/conf.d" "$root/edge/active"
    install -m 644 "$LIB_DIR/edge.compose.yml" "$root/edge/edge.compose.yml"
    if ! cmp -s "$LIB_DIR/edge/edge.conf" "$root/edge/conf.d/edge.conf"; then
        if [[ -f $root/edge/conf.d/edge.conf ]]; then
            cp -p "$root/edge/conf.d/edge.conf" "$root/edge/edge.conf.bak"
        fi
        install -m 644 "$LIB_DIR/edge/edge.conf" "$root/edge/conf.d/edge.conf"
    fi
}

write_active_conf() {
    local color=$1 tmp
    tmp=$(mktemp "$root/edge/active/.active.XXXXXX")
    # shellcheck disable=SC2016
    printf 'set $active_color %s;\nset $active_gateway http://gateway-%s:80;\n' "$color" "$color" >"$tmp"
    chmod 644 "$tmp"
    mv -f "$tmp" "$root/edge/active/active.conf"
}

address_url() {
    local address=$1 host port
    port=${address##*:}
    host=${address%:*}
    if [[ $host == 0.0.0.0 ]]; then
        host=127.0.0.1
    fi
    echo "http://$host:$port"
}

edge_url() {
    address_url "$(edge_compose port edge 80)"
}

wait_edge_color() {
    local color=$1 url
    url=$(edge_url) || return 1
    for _ in {1..20}; do
        if [[ $(curl -fsS --max-time 3 "$url/edge-health" 2>/dev/null || true) == "$color" ]]; then
            return 0
        fi
        sleep 1
    done
    echo "edge가 $color 로 전환되지 않았습니다." >&2
    return 1
}

# edge의 upstream을 바꾸고 reload 한다. 설정 검사에 실패하면 이전 설정으로 되돌린다.
switch_to() {
    local color=$1 backup
    backup=$(mktemp "$root/edge/.active.bak.XXXXXX")
    cp -p "$root/edge/active/active.conf" "$backup" 2>/dev/null || true
    write_active_conf "$color"
    if ! edge_compose exec -T edge nginx -t -q; then
        echo "edge 설정 검사 실패. 이전 설정으로 되돌립니다." >&2
        if [[ -s $backup ]]; then
            mv -f "$backup" "$root/edge/active/active.conf"
        fi
        if [[ -f $root/edge/edge.conf.bak ]]; then
            cp -p "$root/edge/edge.conf.bak" "$root/edge/conf.d/edge.conf"
        fi
        return 1
    fi
    rm -f "$backup" 2>/dev/null || true
    # reload는 새 워커로 설정을 바꾸고, 기존 연결은 끝까지 처리한 뒤 닫는다.
    edge_compose exec -T edge nginx -s reload
    wait_edge_color "$color"
}

# 대기 색 gateway(127.0.0.1:808x)로 직접 검증한다. 트래픽 전환 전 단계.
smoke_color() {
    local color=$1 release=$2 url
    url=$(address_url "$(color_compose "$color" "$release" port gateway 80)") || return 1
    for _ in {1..30}; do
        if curl -fsS --max-time 3 "$url/health" | grep -q '"service":"slotlock"' &&
            curl -fsS --max-time 3 "$url/" | grep -q 'id="root"' &&
            [[ $(curl -sS --max-time 3 -o /dev/null -w '%{http_code}' \
                -H "Authorization: Bearer $(openssl rand -hex 16)" "$url/api/auth/me") == 401 ]]; then
            # A cache failure alone may still leave /health green.
            color_compose "$color" "$release" exec -T api python -c '
from sqlalchemy import text
from redis import Redis
from app.config import get_settings
from app.database import engine

with engine.connect() as conn:
    conn.execute(text("SELECT 1"))
assert Redis.from_url(get_settings().redis_url, socket_timeout=3).ping()
' || return 1
            echo "$color 스모크 테스트 통과 ($url)"
            return 0
        fi
        sleep 2
    done
    echo "$color 스모크 테스트 실패 ($url)" >&2
    return 1
}

start_worker() {
    local color=$1 release=$2
    local running
    color_compose "$color" "$release" up -d --no-build no-show-worker end-reminder-worker
    sleep 3
    running=$(color_compose "$color" "$release" ps --status running --services)
    grep -qx no-show-worker <<<"$running" && grep -qx end-reminder-worker <<<"$running"
}

stop_worker() {
    stop_project "slotlock-prod-$1" no-show-worker
    stop_project "slotlock-prod-$1" end-reminder-worker
}

container_restarts() {
    local ids
    ids=$(project_containers "slotlock-prod-$1" "$2")
    if [[ -z $ids ]]; then
        echo missing
        return
    fi
    # shellcheck disable=SC2086
    docker inspect -f '{{.RestartCount}}' $ids | awk '{ sum += $1 } END { print sum + 0 }'
}
