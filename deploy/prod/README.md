# SlotLock PROD (deploy-node-4) Blue/Green 배포

deploy-node-4 한 대에서 앱 스택을 두 벌(blue, green) 번갈아 띄우고, 항상 떠 있는 edge Nginx가 트래픽을 활성 색으로 넘긴다.

| Compose 프로젝트 | 구성 | 포트 |
| --- | --- | --- |
| `slotlock-prod-edge` | edge Nginx (항상 실행) | `PROD_HTTP_BIND:PROD_HTTP_PORT` (기본 `127.0.0.1:80`) |
| `slotlock-prod-blue` | gateway, api, web, no-show-worker, end-reminder-worker | gateway `127.0.0.1:8081` |
| `slotlock-prod-green` | gateway, api, web, no-show-worker, end-reminder-worker | gateway `127.0.0.1:8082` |

노쇼 워커와 퇴실 알림 워커는 활성 색에서만 실행한다.

## 배포 흐름 (Jenkins `ACTION=deploy`)

1. `deploy.sh`: Alembic 실행 → 대기 색 기동 → 대기 색 gateway로 스모크 테스트 → edge 전환(`nginx -s reload`) → 워커 이동
2. `observe.sh`: 관찰 구간(기본 10분). 아래 중 하나라도 해당하면 `rollback.sh`로 자동 롤백하고 빌드 실패
   - edge 경유 `/health` 3회 연속 실패
   - 활성 색 컨테이너가 멈추거나 재시작됨
   - edge 접근 로그 기준 5xx 비율 1% 초과 (요청 20건 이상일 때)
3. `finalize.sh`: 직전 색 컨테이너를 멈춘다 (삭제하지 않음)

스모크 테스트가 실패하면 대기 색만 내리고, 활성 색은 계속 서비스한다.

## 롤백 (Jenkins `ACTION=rollback`)

`rollback.sh`는 `$root/previous` 릴리스를 대기 색으로 다시 올리고 전환한다. 관찰 구간 안이면 직전 색이 떠 있어 수 초 안에 끝난다.
DB 스키마는 되돌리지 않으므로(Alembic 건너뜀) 마이그레이션은 직전 앱과 호환되게(컬럼 추가 먼저, 삭제는 다음 릴리스) 작성한다.

## deploy-node-4 최초 적용

- 배포 계정에 `docker`, `curl`, `flock`, `awk`가 필요하다 (기존과 동일).
- `~/slotlock-prod/app.env`의 `PROD_HTTP_BIND`, `PROD_HTTP_PORT`는 이제 edge가 사용한다.
- 첫 Blue/Green 배포 때 `deploy.sh`가 구 단일 구성(`slotlock-prod-app`)을 멈추고 edge를 올린다. 이때 몇 초간 응답이 끊길 수 있다. 이후 배포부터는 무중단이다.
- 첫 배포 실패 시 구 구성을 자동으로 다시 시작한다. 안정화되면 `docker compose -p slotlock-prod-app down`으로 구 컨테이너를 지운다.

## 상태 확인

```bash
cat ~/slotlock-prod/active_color                  # 현재 활성 색
curl -s http://127.0.0.1/edge-health              # edge가 보고하는 활성 색
ls -l ~/slotlock-prod/{current,previous,blue,green}
docker ps --filter label=com.docker.compose.project=slotlock-prod-blue
```
