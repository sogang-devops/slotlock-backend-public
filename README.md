# slotlock-backend

**Team:** A+ 원정대 · **Course:** CSE4022

SlotLock(서강대학교 공간 예약 MVP)의 **백엔드** 레포입니다. FastAPI API 서버, 노쇼 처리 워커, PostgreSQL, Redis를 실행합니다.

화면(프론트엔드)과 입구(리버스 프록시)는 별도 레포에서 관리합니다.

| 레포 | 띄우는 컨테이너 |
| --- | --- |
| **slotlock-backend** (이 레포) | `db`, `redis`, `api`, `no-show-worker` |
| [devops-team-project](https://github.com/sogang-devops/devops-team-project) | `web` (프론트엔드) |
| [slotlock-gateway](https://github.com/sogang-devops/slotlock-gateway) | `gateway` (nginx, 80 포트) |

```text
브라우저 ──▶ gateway (:80)
               ├─ /api/*, /health ──▶ api:8000 ──▶ db (PostgreSQL 16)
               │                         └──────▶ redis (가용 슬롯 캐시)
               └─ / (그 외)        ──▶ web:80
                                   no-show-worker ──▶ db

└──────────────── 모두 slotlock-net 네트워크 안 ────────────────┘
```

레포가 달라도 `slotlock-net` 네트워크에서 **서비스 이름**으로 연결됩니다. 아래 약속은 바꾸지 않습니다.

1. 네트워크 이름: `slotlock-net`
2. 서비스 이름과 포트: `api` 8000
3. URL 규칙: API는 `/api/`로 시작, 헬스체크는 `/health`

---

## 기술스택

| 구분 | 사용 기술 |
| --- | --- |
| 애플리케이션 | FastAPI + 동기 SQLAlchemy |
| 데이터 저장 | PostgreSQL 16 |
| 캐시 | Redis |
| 마이그레이션 | Alembic |
| 실행 환경 | Docker Compose |
| CI/CD | Jenkins (빌드·테스트·배포) |

---

## 빠르게 실행하기

세 레포를 **같은 폴더 안에 나란히** 받아 둡니다. 작업 브랜치는 모두 `develop`입니다.

```bash
git clone -b develop https://github.com/sogang-devops/slotlock-backend.git
git clone -b develop https://github.com/sogang-devops/devops-team-project.git
git clone -b develop https://github.com/sogang-devops/slotlock-gateway.git
```

```bash
# 1. 공유 네트워크 생성 (PC당 처음 한 번만)
docker network create slotlock-net

# 2. 백엔드 실행 (이 레포)
cd slotlock-backend
cp .env.example .env        # 값 수정
docker compose up -d --build
docker compose ps

# 3. 프론트엔드·게이트웨이 실행 (화면까지 볼 때)
cd ../devops-team-project && docker compose up -d --build
cd ../slotlock-gateway && docker compose up -d
```

> `network slotlock-net declared as external, but could not be found` 오류가 나면 `docker network create slotlock-net`을 먼저 실행합니다.

Windows PowerShell에서는 환경 파일을 `Copy-Item .env.example .env`로 복사합니다.

`.env`에서는 아래 값만 먼저 확인하면 됩니다.

| 항목 | 설명 |
| --- | --- |
| `POSTGRES_PASSWORD` | PostgreSQL 비밀번호. 예시 값을 안전한 값으로 변경 |
| `SECRET_KEY` | 토큰 서명 키. 32자 이상의 임의 문자열로 변경 |
| `POSTGRES_PORT` | 이미 5432 포트를 사용 중이면 예: `5434`로 변경 |

`docker compose ps`에서 `api`, `db`, `redis`, `no-show-worker`가 모두 `Up`이면 실행 완료입니다. 첫 실행 시 Alembic 마이그레이션과 초기 공간 데이터가 자동 적용됩니다.

| 서비스 | 주소 |
| --- | --- |
| API | http://localhost:8000 |
| API 문서(Swagger) | http://localhost:8000/docs |
| 상태 확인 | http://localhost:8000/health |
| 게이트웨이 경유 | http://localhost/health (gateway 실행 시) |

> 레포 분리 전(devops-team-project)에 쓰던 DB 데이터는 그대로 이어서 씁니다. DB 볼륨 이름을 `devops-team-project_pgdata`로 유지했기 때문입니다. 단, 같은 PC에서 devops-team-project의 예전 `db`·`api` 컨테이너가 떠 있다면 먼저 내립니다 (`cd ../devops-team-project && docker compose down` — `-v`는 붙이지 않음).

초기 개발 계정이 필요하면 `.env`에 아래 값을 설정한 뒤 실행합니다. 실제 비밀번호는 Git에 올리지 않습니다.

```env
SEED_DEMO_ACCOUNTS=true
SEED_ADMIN_EMAIL=admin
SEED_ADMIN_PASSWORD=<set-locally>
SEED_STUDENT_EMAIL=student
SEED_STUDENT_PASSWORD=<set-locally>
```

배포 환경에서는 `SEED_DEMO_ACCOUNTS=false`를 유지합니다. HTTPS로 배포할 때는 `AUTH_COOKIE_SECURE=true`로 설정합니다.

자주 사용하는 명령어:

```bash
docker compose logs api --tail=100   # API 로그 확인
docker compose up -d --build         # 코드 변경 후 다시 빌드·실행
docker compose down                  # 컨테이너 중지 (DB 데이터는 유지)
```

---

## API 영역

| 영역 | 역할 |
| --- | --- |
| Auth | 회원가입·로그인·현재 사용자 조회 |
| Spaces | 공간 목록·상세·운영시간·가용 슬롯 |
| Reservations | 예약·취소·체크인·체크아웃·내 예약 |
| Admin | 운영 설정·예약 현황·시간대 차단 |

시스템 처리:

- **노쇼 처리** — 체크인 유예 시간이 지나도 입실하지 않은 예약을 노쇼로 변경합니다. `no-show-worker`가 1분 간격으로 자동 처리합니다.
- **캐시 갱신** — 예약 상태가 바뀌면 해당 공간의 가용 슬롯 캐시를 비웁니다.

## 초기 공간 데이터

공간 테이블이 비어 있는 경우에만 아래 데이터가 자동 생성됩니다.

- 스터디룸 8개: 로욜라 만레사존·인벤툼 각 4개, 수용 인원은 임시로 10명
- 열람실 7개와 개별 좌석 1,100개: 로욜라 인벤툼 I·II, K관, PA관, J관 일반·노트북전용, MA관
- 모든 초기 공간 운영시간: 매일 06:00–23:00

## 동시성 처리

- PostgreSQL `EXCLUDE USING gist` 제약으로 같은 공간의 활성 예약 시간 중복을 차단합니다.
- 사용자별 advisory lock으로 서로 다른 공간 간 동시 예약 요청도 순서대로 처리합니다.
- 취소·체크인·체크아웃은 행 잠금으로 동시에 수정될 때의 충돌을 방지합니다.
- 충돌한 예약 요청은 HTTP `409 Conflict`로 반환합니다.

---

## 테스트

테스트는 개발 DB가 아닌 `slotlock_test` 데이터베이스에서 실행합니다.

```bash
docker compose exec api sh -c 'TEST_DATABASE_URL="${DATABASE_URL%/slotlock}/slotlock_test" pytest -v'
```

## 마이그레이션

DB 구조 변경은 Alembic으로 관리합니다. API 컨테이너가 시작될 때 `alembic upgrade head`가 자동 실행됩니다.

---

## CI/CD (Jenkins)

이 레포의 `Jenkinsfile`이 백엔드 파이프라인입니다. **이 레포에 push될 때만** 돌기 때문에, 프론트엔드만 바꿨을 때는 백엔드 파이프라인이 돌지 않습니다.

```text
Checkout → Fetch env (배포 서버 .env) → Build Image → Test (임시 스택에서 pytest) → Ship Image → Deploy Backend
```

| 항목 | 값 |
| --- | --- |
| 이미지 | `slotlock-backend-api:latest` (api / no-show-worker 공유) |
| compose 프로젝트 | `slotlock-backend` |
| 배포 서버 폴더 | `~/slotlock-backend` (`.env`, `docker-compose.yml`, `scripts/init-db.sql`만 존재) |
| 재배포 범위 | api / no-show-worker 교체. db / redis는 설정이 바뀌지 않으면 그대로 유지 |
| 테스트 격리 | `docker-compose.ci.yml`로 빌드마다 임시 네트워크·임시 DB 볼륨 사용 |

Jenkins job 설정에서 SCM 저장소를 `https://github.com/sogang-devops/slotlock-backend`, 브랜치를 `develop`, Script Path를 `Jenkinsfile`로 지정합니다.

서버에서 `docker compose up -d --build`로 직접 빌드하지 않습니다. Jenkins가 올린 api 이미지를 덮어씁니다.

### 배포 서버 이전 (최초 1회)

레포 분리 전에는 백엔드가 `~/devops-team-project`의 `devops-team-project` 프로젝트로 떠 있었습니다. 새 파이프라인을 처음 돌리기 전에 서버에서 `.env`만 준비하면 됩니다.

```bash
# 백엔드 전용 폴더와 .env 준비 (기존 .env 재사용)
mkdir -p ~/slotlock-backend
cp ~/devops-team-project/.env ~/slotlock-backend/.env
```

그다음 Jenkins에서 slotlock-backend 파이프라인을 실행합니다. Deploy 단계가 새 컨테이너를 올리기 직전에 예전 프로젝트의 `db`, `redis`, `api`, `no-show-worker` 컨테이너를 자동으로 지웁니다 (같은 DB 볼륨을 두 postgres가 동시에 쓰는 것을 막기 위함). DB 볼륨은 지우지 않고 이름을 유지하므로 데이터는 그대로 이어지고, `web`은 건드리지 않습니다.

이전 후 확인:

```bash
docker compose -p slotlock-backend ps    # db, redis, api, no-show-worker가 Up
docker compose -p devops-team-project ps # web만 남아 있음
curl http://localhost/health             # gateway 경유 {"status":"ok",...}
```

이전 후에는 `~/devops-team-project`에서 `docker compose up -d`(서비스 지정 없이)를 실행하지 않습니다. 예전 compose 파일에 db·api가 남아 있으면 같은 DB 볼륨으로 두 번째 postgres가 뜹니다. 프론트 재배포는 `docker compose up -d --no-deps web`처럼 web만 지정합니다.
