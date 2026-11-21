# AIOps 웹훅: 장애 유형 진단

Grafana 알림 → `webhook.py` → (지표 + /health 탐침) → **규칙으로 장애 유형 확정** → Discord 전송 → Claude가 그 진단을 설명.

Claude는 원인을 추측하지 않고 규칙 엔진이 확정한 `진단`(유형, 근거, 확인 못한 것)을 설명만 합니다. Claude 호출이 실패해도 규칙 기반 진단은 항상 전달됩니다.

## 구분하는 장애 유형 (`diagnose.py`)

| 유형 | 판별 근거 |
|---|---|
| 서버 전체 도달 불가 | api, cAdvisor, node-exporter 지표가 모두 없음 + /health 연결 실패 |
| 프로세스 다운 (OOM / 크래시 루프 / 중지) | cAdvisor에서 api 컨테이너가 안 보임, OOM 이벤트, 최근 15분 재시작 횟수 |
| 먹통 | 컨테이너는 실행 중인데 /health 가 응답 없음(read timeout). CPU·메모리 포화 여부 함께 표시 |
| 의존성 장애 | db / redis 컨테이너가 안 보임 |
| 자원 고갈 | api 메모리·CPU, 서버 메모리·디스크·부하 |
| 워커 중지 | no-show-worker 컨테이너가 안 보임 |
| 오류율·지연 증가 | 5xx 5% 이상 또는 p95 1초 이상 (원인 불명이면 확신도 낮음) |

근거가 부족하면 확신도를 낮추고 `확인 못한 것`에 적습니다. 로그(Loki)가 없으므로 "왜 종료됐나" 같은 원인은 단정하지 않습니다.

## 환경변수

| 이름 | 기본값 | 설명 |
|---|---|---|
| `AIOPS_WEBHOOK_TOKEN` | (필수) | Grafana 웹훅 인증 토큰 |
| `PROMETHEUS_URL` | `http://127.0.0.1:7070` | Prometheus 주소. 웹훅 컨테이너(`slotlock-aiops`)가 Grafana와 같은 도커 네트워크이므로 `http://prometheus:9090` |
| `HEALTH_URL` | (없음) | 웹훅 컨테이너에서 접근 가능한 `/health` 주소. Prometheus가 api를 수집하는 주소와 같은 `http://192.0.2.3:8000/health`. **설정을 강하게 권장** (죽음과 먹통을 구분) |
| `LOG_WINDOW_MINUTES` | `120` | 로그 조회 기간(분). 장애 직전의 마지막 로그를 놓치지 않도록 넉넉하게 봅니다 |
| `LOKI_URL` | (없음) | 팀 서버 Loki 주소 `http://192.0.2.3:3100`. 없으면 로그 없이 진단하고 "확인 못한 것"에 표시 |
| `DISCORD_WEBHOOK_URL` | (없음) | 결과를 보낼 Discord 웹훅 |
| `ANTHROPIC_API_KEY` | (없음) | 없으면 Claude 설명은 건너뜀 |
| `ANTHROPIC_MODEL` | `claude-haiku-4-5` | 설명 품질을 더 높이려면 상위 모델로 변경 |
| `API_JOB` / `CADVISOR_JOB` / `NODE_JOB` | `slotlock-api` / `cadvisor` / `node` | Prometheus job 이름 (팀 Prometheus 기준으로 확인한 값) |
| `TEAM_HOST` | `192.0.2.3` | 팀 서버 주소. `node`/`cadvisor` job 에는 다른 서버도 섞여 있어 이 주소의 instance 만 조회 |
| `API_CONTAINER_RE` 등 | `.*backend-api.*` 등 | cAdvisor `name` 라벨과 맞는 컨테이너 이름 정규식 (`DB_`, `REDIS_`, `WORKER_` 도 동일) |

## 민감값 가리기 (`redact.py`)

Claude와 Discord로 보내기 전에 토큰, 비밀번호, API 키, 이메일, Discord 웹훅 주소, IP, 긴 임의 문자열을 가립니다.

## 로그 수집 (팀 서버의 Loki + Alloy)

`docker-compose.yml`의 `loki`, `alloy`가 팀 서버의 **SlotLock 컨테이너 로그만** 수집합니다 (compose 프로젝트가 `slotlock-*`인 컨테이너, 7일 보관). 같은 서버의 다른 스택 로그와 개인 서버의 Loki는 쓰지 않습니다.

- Loki는 `EXPORTER_BIND_IP`(Tailscale IP)의 `:3100`에만 열립니다. 웹훅이 이 주소로 서비스별 최근 로그(api 30줄, 워커 15줄, db 15줄, redis 10줄)를 조회합니다. 조회 기간은 기본 2시간(`LOG_WINDOW_MINUTES`)입니다. 보내는 양은 기간이 아니라 줄 수 상한(70줄, 6,000자)이 정하고, 기간은 "최신 줄을 얼마나 거슬러 찾을지"만 정합니다. 각 줄에 UTC 시각을 붙이고 현재 시각도 함께 보내서, Claude가 오래된 줄을 원인으로 단정하지 않게 합니다. api는 `/metrics`·`/health` 접근 로그를 제외합니다.
- 로그는 Claude로 보내기 전에 민감값을 가리고, 전체 6,000자로 제한합니다. 로그 안의 문장은 지시로 취급하지 않도록 프롬프트에 명시했습니다.
- 로그의 알려진 패턴(QueuePool 고갈, DB 연결 오류, 메모리 부족, 스택트레이스)은 규칙이 먼저 세어 `근거`에 넣고, 로그 원문은 Claude 설명 단계에서만 사용합니다.
- 서버가 통째로 죽으면 Loki도 같이 죽으므로 그 경우 로그는 없고 `host_unreachable` 진단만 나갑니다.

## 알림 흐름과 셀프힐링

- 장애 발생: Grafana 기본 Discord 알림(`[FIRING]`)과 이 웹훅의 진단·AI 분석 메시지가 함께 갑니다.
- 복구: Grafana 기본 Discord가 `[RESOLVED]`를 보냅니다. 웹훅은 복구 알림을 무시합니다(복구에는 AI 분석이 필요 없음).

`remediate.py`는 LLM·로그·알림 문구가 아니라 규칙 기반 `진단 유형`에서만 고정된 Compose 동작을 선택합니다. 기본값은 **dry-run**이며 Discord에는 실행했을 동작을 표시합니다.

| 진단 유형 | 동작 |
|---|---|
| `hang` | api 재시작 |
| `process_down` | api 기동 |
| `worker_down` | no-show-worker 기동 |
| `exporter_down` | cAdvisor/node-exporter 기동 |
| `dependency_down` | 기본 차단, `SELF_HEAL_ALLOW_DEPENDENCIES=true`일 때만 db/redis 기동 |
| 자원 고갈·지연 증가·호스트 장애 | 자동 실행 안 함 |

실제 실행에는 아래 설정이 모두 필요합니다. 같은 동작은 기본 30분에 2회로 제한하며, 실패·상한 도달도 Discord에 남깁니다.

```bash
SELF_HEAL_ENABLED=true
SELF_HEAL_DRY_RUN=false
SELF_HEAL_TRANSPORT=ssh
SELF_HEAL_SSH_HOST=192.0.2.5
SELF_HEAL_SSH_USER=deploy-user
SELF_HEAL_SSH_KEY=/run/secrets/self-heal-ssh
# 필요할 때만 DB/Redis 자동 기동 허용
SELF_HEAL_ALLOW_DEPENDENCIES=true
```

웹훅 컨테이너는 기본 Compose 배포에서 Docker socket을 받지 않으므로, 위 SSH 설정 없이 실제 복구가 실행되지 않습니다. `docker-compose.selfheal.yml`은 실제 Docker 제어 실험 전용이며 기본 배포에 포함하지 않습니다. Jenkins는 여러 줄 환경 파일을 Base64 Secret text(`slotlock-aiops-env-b64`)로 보관하고, 배포 중에만 서버의 `.aiops.env`로 복원합니다.

## Claude 분석과 Discord 승인 롤백

`ANTHROPIC_API_KEY`가 설정되면 Discord 진단 뒤에 Claude 분석을 붙입니다. 분석은 "근본 원인 후보"로만 표현하며, 규칙 엔진의 진단·근거보다 강한 결론을 만들지 않습니다.

Discord에서 실제 롤백 버튼을 쓰려면 **incoming webhook만으로는 부족**하고 Discord Application을 만들어 Interactions Endpoint를 아래 ngrok HTTPS 주소로 등록해야 합니다. ngrok은 서버가 외부로 연결하는 방식이라 학교망에서 공인 443 포트를 열 필요가 없습니다.

```text
https://endpoint-13.invalid/discord/interactions
```

`.aiops.env`에 아래 값을 넣은 뒤에만 버튼이 나타나고 동작합니다.

```bash
DISCORD_ROLLBACK_BUTTONS=true
DISCORD_APPLICATION_PUBLIC_KEY=<Discord Application Public Key>
DISCORD_ROLLBACK_USER_IDS=<롤백을 허용할 Discord 사용자 ID,쉼표구분>
DISCORD_BOT_TOKEN=<set-locally>
SELF_HEAL_ENABLED=true
SELF_HEAL_DRY_RUN=false
```

버튼은 같은 Discord Application의 봇 메시지로 보냅니다. 봇을 대상 서버에 `bot`과 `applications.commands` scope로 초대하고, `DISCORD_BOT_TOKEN`은 Jenkins Secret text `slotlock-discord-bot-token`으로만 저장합니다. 버튼을 끄거나 봇 토큰이 없으면 기존 incoming webhook 알림 방식으로 동작합니다.

롤백 버튼은 **Jenkins의 Deploy Backend 단계에서 실제 컨테이너 교체를 시도한 뒤 배포가 실패하고, 직전 이미지가 서버에 실제로 보관된 경우에만** 전송됩니다. 일반 Grafana 장애 알림은 배포 회귀인지 증명할 수 없으므로 셀프힐링 결과와 점검 절차만 보냅니다.

버튼 요청은 Discord Ed25519 서명과 허용 사용자 ID를 모두 검증합니다. 통과하면 Jenkins가 직전 배포 전에 보존한 `slotlock-backend-api:previous` 이미지를 `api`, `no-show-worker`에 적용하고 `/health`를 확인합니다. 검증에 실패하면 방금 실행 중이던 이미지를 자동으로 다시 적용합니다. DB·Redis·볼륨은 롤백 대상이 아닙니다.

## 배포 시 주의

`webhook.py`는 같은 폴더의 `diagnose.py`, `redact.py`를 import합니다. **세 파일을 함께 배포**해야 합니다(`webhook.py`만 복사하면 시작 시 ImportError).

## 실행과 테스트

```bash
cd monitoring/aiops
uvicorn webhook:app --host 127.0.0.1 --port 8088
pytest   # 규칙 분류와 가리기 단위 테스트 (DB 불필요)
```

## 한계 (확인 필요)

- `build_queries()`의 쿼리 21개는 팀 Prometheus(Grafana 데이터소스 `prometheus`)에서 실제로 실행해 오류 없이 값이 나오는 것을 확인했습니다(2026-11-16). 5xx가 없을 때와 api 컨테이너에 메모리 제한이 없을 때는 결과가 비는 것이 정상입니다.
- **장애 상황(컨테이너 중지, 먹통 등)에서의 동작은 실제로 재현해 보지 않았습니다.** 단위 테스트(가짜 지표)로만 검증했습니다.
- 웹훅 컨테이너에서 `HEALTH_URL`로 실제 접속되는지는 확인하지 못했습니다(아래 명령으로 확인).
- Prometheus·Grafana·웹훅이 팀 서버와 같은 호스트에서 도는 경우, 서버가 통째로 죽으면 알림 자체가 오지 않습니다(`host_unreachable` 진단은 모니터링이 다른 서버에 있을 때만 의미가 있음).
- 컨테이너 이름 정규식이 안 맞으면 컨테이너 상태를 "확인 불가"로 처리하고 그 사실을 `확인 못한 것`에 표시합니다. 이 경우 확신도가 낮아집니다.
- 에러 로그가 없어서 "왜 죽었나"의 세부 원인은 알 수 없습니다. Loki를 붙이면 개선됩니다.
