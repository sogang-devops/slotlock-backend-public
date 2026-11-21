# AIOps 셀프힐링 실험 보고서

작성일: 2026-11-21

## 목표

Grafana 알림과 규칙 기반 진단 결과를 사용해, 정해진 Compose 서비스에만 제한된 자동 복구를 수행한다. LLM 응답·로그·알림 문구로 명령을 생성하지 않는다.

## 구현 실험 결과

| 실험 | 결과 | 남긴 구현 | 근거 |
|---|---|---|---|
| 진단 유형에서 고정된 복구 계획 선택 | 성공 | `remediate.py` | `hang`, `process_down`, `worker_down`, `exporter_down`만 허용 목록으로 선택 |
| 기본 dry-run | 성공 | `SELF_HEAL_ENABLED=false`, `SELF_HEAL_DRY_RUN=true` 기본값 | 설정 없이는 SSH나 Docker 명령을 실행하지 않음 |
| 확신도·횟수 제한 | 성공 | 중간 이상 확신도, 기본 30분 2회 제한 | 재시작 루프 방지 |
| SSH 기반 실제 복구 실행기 | 코드 검증 완료, 실서버 미검증 | 고정된 `docker compose` 명령만 실행 | SSH 키·호스트·사용자·transport가 모두 없으면 차단 |
| DB/Redis 자동 기동 | 조건부 구현 | `SELF_HEAL_ALLOW_DEPENDENCIES=true` 필요 | 기본값으로는 실행하지 않음 |
| 원인 불명 지연·자원 고갈·호스트 장애 자동 복구 | 제외 | 없음 | 재시작이 데이터 손실·장애 확대를 유발할 수 있어 자동화 근거가 부족함 |

## 자동 복구 매핑

| 진단 | 동작 | 기본 상태 |
|---|---|---|
| `hang` | api 재시작 | dry-run |
| `process_down` | api 기동 | dry-run |
| `worker_down` | no-show-worker 기동 | dry-run |
| `exporter_down` | cAdvisor, node-exporter 기동 | dry-run |
| `dependency_down` | db, redis 기동 | 명시적 opt-in 필요 |

## 검증 결과

- 단위 테스트: `pytest monitoring/aiops/test_diagnose.py monitoring/aiops/test_remediate.py -q`
- 결과: 35 passed
- 문법 검사: `python -m py_compile monitoring/aiops/webhook.py monitoring/aiops/remediate.py` 통과
- 실서버 SSH 접속: 미검증. 실행 환경에서 `192.0.2.5:22` 연결 시간이 초과했다.

## 실서버 실험 순서

1. 테스트 Discord 웹훅과 AIOps 웹훅 배포 위치를 설정한다.
2. `SELF_HEAL_ENABLED=false` 상태로 Grafana firing 알림을 보내 Discord의 `dry_run` 메시지를 확인한다.
3. api를 중지해 `process_down` 진단과 dry-run 계획을 확인한 뒤, Compose로 수동 복구한다.
4. `SELF_HEAL_ENABLED=true`, `SELF_HEAL_DRY_RUN=false`에서 api 중지·worker 중지·api 응답 정지 실험을 하나씩 수행한다.
5. 매 실험마다 복구 후 `/health`, Grafana resolved, Discord 결과 및 쿨다운 동작을 기록한다.
6. 실패하거나 위험한 자동 동작은 `SAFE_ACTIONS`에서 제거한다.

## 운영 활성화 전 필요 항목

- AIOps 실행 위치에서 배포 서버로 연결되는 SSH 키와 known_hosts
- 테스트용 `DISCORD_WEBHOOK_URL`
- Grafana 알림 webhook endpoint 및 `AIOPS_WEBHOOK_TOKEN`
- `PROMETHEUS_URL`, `HEALTH_URL`, `LOKI_URL`의 실제 접근 경로
