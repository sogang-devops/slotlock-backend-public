# SlotLock 스테이징 운영

[최종 아키텍처](https://docs.example.org/team)의 배포 흐름을 따른다. deploy-node-1 Jenkins가 백엔드 `release/*` 브랜치와 해당 브랜치가 지정한 프론트엔드·Gateway 커밋을 검증한다. 검증을 통과한 두 앱 이미지를 deploy-node-1 레지스트리에 게시하고, deploy-node-2에서 같은 이미지 다이제스트를 받아 배포한다. deploy-node-3은 스테이징 PostgreSQL 16과 Redis 7의 데이터를 보관한다.

| 서버 | 구성 |
| --- | --- |
| deploy-node-1 | Multibranch Pipeline, 팀 Docker 레지스트리 |
| deploy-node-2 | Nginx Gateway, 프론트엔드, FastAPI, 노쇼 워커. Compose 프로젝트 `slotlock-stg-app` |
| deploy-node-3 | PostgreSQL, Redis. Compose 프로젝트 `slotlock-stg-data` |

## 1. deploy-node-3 데이터 서비스

deploy-node-3에 아래 파일 두 개를 놓는다. deploy-node-2과 deploy-node-3의 Tailscale 경로가 달라 현재 구성에서는 SSH 터널을 사용한다. `STG_DATA_BIND=127.0.0.1`로 지정해 DB와 Redis 포트를 deploy-node-3 내부에서만 받는다. [Docker 방화벽 규칙](https://docs.docker.com/engine/network/packet-filtering-firewalls/)을 참고한다.

```bash
install -d -m 700 "$HOME/slotlock-staging-data"
install -m 644 deploy/staging/data.compose.yml "$HOME/slotlock-staging-data/"
install -m 600 deploy/staging/data.env.example "$HOME/slotlock-staging-data/data.env"
```

`data.env`의 `POSTGRES_PASSWORD`와 `REDIS_PASSWORD`에는 각각 `openssl rand -hex 24`로 생성한 별도 값을 넣는다. 이후 deploy-node-3에서 데이터 서비스를 실행한다.

```bash
cd "$HOME/slotlock-staging-data"
docker compose --env-file data.env -f data.compose.yml up -d --wait
docker compose --env-file data.env -f data.compose.yml ps
```

빈 DB에서는 앱이 Alembic 스키마를 적용한 뒤 기존 공간 시드를 적재한다. 시드에 추가할 QA 계정은 스테이징에서 생성한다. DB와 Redis는 각각 프로젝트 전용 볼륨에 보관된다.

## 2. deploy-node-2 앱 서버

```bash
install -d -m 700 "$HOME/slotlock-staging"
install -m 600 deploy/staging/app.env.example "$HOME/slotlock-staging/app.env"
```

- deploy-node-2의 `~/slotlock-staging-data-link`에 `data-tunnel.compose.yml`과 `data-tunnel/Dockerfile`, 터널용 `id_ed25519`와 검증된 deploy-node-3 `known_hosts`를 둔다. `tunnel.env`에 `STG_DATA_SSH=sogang008@192.0.2.9`을 설정한다. `STG_TUNNEL_UID`와 `STG_TUNNEL_GID`에는 deploy-node-2에서 터널 키를 소유한 계정의 `id -u`와 `id -g` 값을 넣는다. deploy-node-3의 터널 공개키는 `127.0.0.1:5432`와 `127.0.0.1:6379`로의 포워딩만 허용한다.
- deploy-node-2에서 `docker compose --env-file tunnel.env -f data-tunnel.compose.yml up -d --build`를 실행한다. deploy-node-2의 API와 워커는 전용 Docker 네트워크 안에서 `staging-data:15432`(PostgreSQL)와 `staging-data:16379`(Redis)로 연결한다. 터널 서비스는 호스트 포트를 공개하지 않는다.
- 두 연결 URL에 터널 주소·포트와 1단계의 비밀번호를 넣고 `SECRET_KEY`에는 `openssl rand -hex 32`로 생성한 값을 넣는다. 완성한 파일을 Jenkins 폴더의 Secret file `slotlock-stg-app-env`에 등록한다. Jenkins는 해당 파일을 배포할 릴리스에 권한 `600`으로 전송한다. 이전 방식으로 배포한 릴리스는 복구 시 deploy-node-2의 `~/slotlock-staging/app.env`를 참조한다.
- 현재 deploy-node-2 Gateway 주소는 `http://192.0.2.8:18080`이며, 기본 바인드는 `127.0.0.1:18080`이다. 팀 QA가 직접 접속하려면 허용된 deploy-node-2 인터페이스 주소를 `STG_HTTP_BIND`로 지정한다. HTTPS 진입점이 구성되면 `AUTH_COOKIE_SECURE=true`로 설정한다.
- 배포용 계정에 Docker Compose, Bash, curl, flock 및 레지스트리 읽기 접근이 필요하다. 레지스트리 인증을 사용하는 경우 해당 계정에서 `docker login`을 해 둔다. 로그인과 이미지 pull을 deploy-node-2에서 먼저 확인한다.
- deploy-node-1 Jenkins용 SSH 공개키를 deploy-node-2의 배포 계정에 등록한다. deploy-node-2의 SSH 호스트 키는 관리 경로에서 확인한 뒤 Jenkins의 known_hosts 자격 증명에 추가한다.

## 3. deploy-node-1 Jenkins와 레지스트리

현재 deploy-node-1 레지스트리는 `192.0.2.7:5000`에서 TLS와 계정 인증을 사용한다. deploy-node-1과 deploy-node-2 Docker의 레지스트리별 CA 위치는 `/etc/docker/certs.d/192.0.2.7:5000/ca.crt`이다. 두 실행 호스트는 Linux x86_64다.

| 설정 | 값 또는 역할 |
| --- | --- |
| 작업 유형 | Multibranch Pipeline |
| Branch Source | Git, `https://github.com/sogang-devops/slotlock-backend.git` |
| Branch filter | Wildcard `release/*`, 브랜치만 검색 |
| Script Path | `Jenkinsfile.staging` |
| Scan trigger | 주기적 검색을 켜서 새 릴리스 브랜치를 발견한다. 파이프라인의 SCM polling은 발견된 브랜치의 업데이트를 확인한다. |
| 실행 노드 환경 변수 | `STG_REGISTRY`는 deploy-node-1의 `host:port`, `STG_APP_SSH`는 deploy-node-2의 `user@host` |
| `github-pat` | GitHub 저장소 3개를 읽을 수 있는 Username with password 자격 증명. Branch Source에도 지정한다. |
| `slotlock-stg-app-ssh` | deploy-node-2 배포용 SSH Username with private key |
| `slotlock-stg-known-hosts` | deploy-node-2 호스트 키를 담은 Secret file |
| `slotlock-stg-app-env` | 앱 런타임 환경을 담은 Secret file. PostgreSQL·Redis 접속 정보와 앱 서명 키를 포함한다. |
| `slotlock-stg-registry-push` | deploy-node-1 레지스트리 push용 Username with password |

Jenkins 실행 노드는 Git, Docker, Bash, OpenSSH, OpenSSL을 사용한다. Pipeline, Git, JUnit, SSH Agent, Credentials Binding 플러그인을 사용한다. [Jenkins Multibranch Pipeline](https://www.jenkins.io/doc/book/pipeline/multibranch/)을 참고한다.

## 4. 릴리스 검증

1. 이 설정이 반영된 백엔드 커밋에서 `release/<버전>`을 만든다. 같은 브랜치의 `frontend.ref`와 `gateway.ref`에 QA 대상 커밋의 전체 SHA를 기록한다. 백엔드 브랜치의 커밋이 릴리스 전체를 식별한다.
2. Jenkins에서 백엔드·프론트 빌드, 임시 PostgreSQL에서의 pytest, Gateway 설정 검사 결과를 확인한다. Jenkins 빌드 산출물 `release.env`에서 게시한 이미지 다이제스트와 저장소별 커밋을 확인한다.
3. deploy-node-2에서 Gateway의 `/health`, `/`, `/api/auth/me`를 순서대로 검증한다. 배포 스크립트는 워커 실행 상태, deploy-node-3 PostgreSQL의 `SELECT 1`, 인증된 Redis `PING`까지 확인한다.

배포는 deploy-node-2에서 잠금으로 직렬화한다. 새 앱 구동 전에 Alembic을 실행한다. 이후 기동이나 검증이 실패하면 직전 정상 앱 구성을 복구하고 Jenkins 빌드는 실패로 종료한다. DB 스키마는 올린 버전을 유지하므로 직전 앱과 호환되는 마이그레이션을 준비한다. 스키마 복구 연습은 deploy-node-3의 스테이징 백업을 별도로 사용한다.

`~/slotlock-staging/current`는 마지막으로 검증을 통과한 릴리스를 가리킨다. 트러블슈팅 시 해당 경로의 `release.env`로 실행 이미지와 소스 커밋을 확인한다. 이전 앱 복구에 필요한 릴리스 디렉터리와 레지스트리 다이제스트는 QA 기간 동안 보관한다.
