pipeline {
    agent any

    environment {
        REMOTE_USER     = "${env.SLOTLOCK_REMOTE_USER}"
        REMOTE_HOST     = "${env.SLOTLOCK_REMOTE_HOST}"
        REMOTE_PATH     = "${env.SLOTLOCK_REMOTE_PATH}"
        REPO_URL        = 'https://github.com/sogang-devops/slotlock-backend'
        BRANCH_NAME     = 'develop'
        REPO_DIR        = 'slotlock-backend'                  // 배포 서버의 백엔드 전용 디렉터리 (.env, compose 파일만 존재 — 소스 코드 없음)
        COMPOSE_PROJECT = 'slotlock-backend'                  // docker-compose.yml의 name:과 동일. 프론트·gateway와는 slotlock-net 네트워크로 연결
        IMAGE           = 'slotlock-backend-api:latest'       // api / no-show-worker가 공유하는 이미지 (docker-compose.yml image: 필드와 동일)
        AIOPS_IMAGE     = 'slotlock-aiops:latest'
        // AIOps의 장애 진단 알림(DISCORD_WEBHOOK_URL)은 이 설정과 별개로 동작한다.
        DEPLOY_NOTIFICATIONS_ENABLED = 'true'
        // Deploy Backend 단계까지 도달해 실제 컨테이너 교체를 시도한 경우에만
        // 실패 알림에 롤백 승인 버튼을 허용한다.
        DEPLOYMENT_CHANGED = 'false'
        DEPLOYMENT_SUCCEEDED = 'false'
        ROLLBACK_CANDIDATE_AVAILABLE = 'false'
        LEGACY_PROJECT  = 'devops-team-project'               // 레포 분리 전 백엔드가 떠 있던 compose 프로젝트 (이전 확인용)

        CI_PROJECT      = "slotlock-ci-${env.BUILD_NUMBER}"   // Test 단계에서만 쓰는 임시(격리) 스택 이름
        CI_FILES        = "-f docker-compose.yml -f docker-compose.ci.yml"
    }

    parameters {
        choice(
            name: 'AIOPS_EXPERIMENT',
            choices: ['none', 'worker_down', 'api_down'],
            description: '기본값은 실험 안 함. 선택 시 배포 성공 후 허용된 서비스 하나만 중지해 셀프힐링을 검증합니다.'
        )
        choice(
            name: 'ROLLBACK_EXPERIMENT',
            choices: ['none', 'controlled_health_failure'],
            description: '기본값은 실험 안 함. 통제 실험은 새 배포 직후 API만 중지해 Discord 롤백 승인 흐름을 검증하며, 3분 자동 복구 안전장치를 둡니다.'
        )
    }

    options {
        timeout(time: 20, unit: 'MINUTES')
        disableConcurrentBuilds()
    }

    stages {
        stage('Checkout') {
            steps {
                git url: "${REPO_URL}",
                    branch: "${BRANCH_NAME}",
                    credentialsId: 'github-pat'
            }
        }

        stage('Validate Parameters') {
            steps {
                script {
                    if (params.AIOPS_EXPERIMENT != 'none' && params.ROLLBACK_EXPERIMENT != 'none') {
                        error('셀프힐링 실험과 롤백 실험은 동시에 실행할 수 없습니다.')
                    }
                }
            }
        }

        // 별도 Secret file 크리덴셜을 새로 만드는 대신, 배포 서버에 이미 있는 진짜 .env를
        // 그대로 가져와 쓴다 (roy의 방식은 .env가 크리덴셜/서버 두 곳에 있어 갱신을 두 번 해야 하는 단점이 있었음).
        stage('Fetch env from deploy server') {
            steps {
                sshagent(credentials: ['deploy-key']) {
                    sh '''#!/bin/bash
                        set -euo pipefail
                        scp -o StrictHostKeyChecking=accept-new \
                            "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}/${REPO_DIR}/.env" .env
                        chmod 600 .env
                    '''
                }
            }
        }

        stage('Build Image') {
            steps {
                sh '''#!/bin/bash
                    set -euo pipefail

                    build_log=$(mktemp)
                    cleanup_build_log() { rm -f "$build_log"; }
                    trap cleanup_build_log EXIT

                    if ! docker compose -p "$COMPOSE_PROJECT" build api aiops 2>&1 | tee "$build_log"; then
                        # Docker BuildKit의 로컬 snapshot 메타데이터가 깨진 경우에만
                        # 빌드 캐시를 지우고 한 번 재시도한다. 이미지/컨테이너/볼륨은 건드리지 않는다.
                        if grep -Eq 'failed to prepare extraction snapshot|parent snapshot .* does not exist' "$build_log"; then
                            echo "Docker build cache corruption detected; pruning builder cache and retrying once"
                            docker builder prune -af
                            : > "$build_log"
                            docker compose -p "$COMPOSE_PROJECT" build api aiops
                        else
                            exit 1
                        fi
                    fi

                    trap - EXIT
                    cleanup_build_log

                    docker image inspect "$IMAGE" > /dev/null
                    docker image inspect "$AIOPS_IMAGE" > /dev/null
                    echo "Built image: $IMAGE"
                '''
            }
        }

        stage('Test') {
            steps {
                sh '''#!/bin/bash
                    set -euo pipefail

                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES up -d db redis api

                    echo "api 기동 대기 중..."
                    for i in $(seq 1 30); do
                        if docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES logs api 2>&1 | grep -q "Application startup complete"; then
                            break
                        fi
                        sleep 2
                    done

                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES exec -T db \
                        psql -U slotlock -d slotlock -c "CREATE DATABASE slotlock_test" || true

                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES exec -T api sh -c '
                        pip install --no-cache-dir python-dotenv &&
                        TEST_DATABASE_URL="${DATABASE_URL%/slotlock}/slotlock_test" pytest -v
                    '
                '''
            }
        }

        stage('Test AIOps Rules') {
            steps {
                // AIOps 컨테이너와 같은 Python 3.12 환경에서 알림·롤백 분기 규칙을 검증한다.
                // pytest는 운영 이미지에 넣지 않고 CI 컨테이너 실행 때만 설치한다.
                sh '''#!/bin/bash
                    set -euo pipefail
                    docker run --rm --entrypoint sh "$AIOPS_IMAGE" -c '
                        pip install --no-cache-dir "pytest==8.3.4"
                        pytest -q
                    '
                '''
            }
        }

        stage('Ship Image') {
            steps {
                sshagent(credentials: ['deploy-key']) {
                    sh '''#!/bin/bash
                        set -euo pipefail
                        SSH_OPTS="-o StrictHostKeyChecking=accept-new"

                        # 1. 배포 디렉터리 준비
                        ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" "mkdir -p '${REMOTE_PATH}/${REPO_DIR}'"

                        # 2. 이미지 전송 (압축 → SSH → load)
                        # 롤백 승인 시 쓸 직전 api 이미지를 새 이미지를 받기 전에 보존한다.
                        ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" \
                            "docker image inspect '$IMAGE' >/dev/null 2>&1 && docker image tag '$IMAGE' 'slotlock-backend-api:previous' || true"
                        docker save "$IMAGE" | gzip | \
                            ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" 'gunzip | docker load'
                        docker save "$AIOPS_IMAGE" | gzip | \
                            ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" 'gunzip | docker load'

                        # 3. compose 파일, AIOps·로그 수집 설정 전송 (.env는 서버에 있는 것을 그대로 사용)
                        # compose가 bind mount 하는 파일은 서버에 반드시 있어야 한다. 없으면 Docker가 빈 디렉터리를 만들어 컨테이너 기동이 실패한다.
                        R="${REMOTE_PATH}/${REPO_DIR}"
                        ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" "mkdir -p '$R/scripts' '$R/monitoring/loki' '$R/monitoring/aiops'"
                        # 이전 배포 실패로 Docker가 만든 빈 디렉터리가 남아 있으면 제거 (파일이거나 비어 있지 않으면 건드리지 않음)
                        ssh $SSH_OPTS "${REMOTE_USER}@${REMOTE_HOST}" "rmdir '$R/monitoring/loki/loki-config.yaml' '$R/monitoring/loki/alloy-config.alloy' 2>/dev/null || true"
                        scp $SSH_OPTS docker-compose.yml docker-compose.selfheal.yml Dockerfile.aiops "${REMOTE_USER}@${REMOTE_HOST}:$R/"
                        scp $SSH_OPTS scripts/init-db.sql "${REMOTE_USER}@${REMOTE_HOST}:$R/scripts/"
                        scp $SSH_OPTS monitoring/loki/loki-config.yaml monitoring/loki/alloy-config.alloy "${REMOTE_USER}@${REMOTE_HOST}:$R/monitoring/loki/"
                        scp $SSH_OPTS monitoring/aiops/webhook.py monitoring/aiops/diagnose.py monitoring/aiops/redact.py monitoring/aiops/remediate.py monitoring/aiops/runtime_state.py monitoring/aiops/ssh_policy.py monitoring/aiops/requirements.txt "${REMOTE_USER}@${REMOTE_HOST}:$R/monitoring/aiops/"

                    '''
                }
                // AIOps 비밀값(Discord, webhook 토큰, 관측 주소)은 Jenkins Secret text에서만 읽고
                // 배포 서버의 권한 600 파일로 전송한다. Git 저장소나 콘솔에 노출하지 않는다.
                sshagent(credentials: ['deploy-key']) {
                    withCredentials([
                        string(credentialsId: 'slotlock-aiops-env-b64', variable: 'AIOPS_ENV_B64'),
                        string(credentialsId: 'slotlock-aiops-experiment-settings', variable: 'AIOPS_EXPERIMENT_SETTINGS'),
                        string(credentialsId: 'slotlock-dev-aiops-discord-webhook', variable: 'DISCORD_WEBHOOK_URL'),
                        string(credentialsId: 'slotlock-discord-deploy', variable: 'DISCORD_ROLLBACK_WEBHOOK_URL'),
                        string(credentialsId: 'slotlock-discord-bot-token', variable: 'DISCORD_BOT_TOKEN'),
                        string(credentialsId: 'slotlock-anthropic-api-key', variable: 'ANTHROPIC_API_KEY'),
                        string(credentialsId: 'slotlock-ngrok-authtoken', variable: 'NGROK_AUTHTOKEN'),
                        sshUserPrivateKey(credentialsId: 'deploy-key', keyFileVariable: 'AIOPS_SSH_KEY'),
                    ]) {
                        sh '''#!/bin/bash
                            set -euo pipefail
                            printf '%s' "$AIOPS_ENV_B64" | base64 -d > .aiops.env
                            # Jenkins Secret text 입력은 줄바꿈을 보존하지 않는 UI가 있어 base64 단일 줄로
                            # 보관하고 여기서만 복원한다. 기존 Discord·관측 비밀값은 건드리지 않는다.
                            printf '\n' >> .aiops.env
                            printf '%s' "$AIOPS_EXPERIMENT_SETTINGS" | base64 -d >> .aiops.env
                            printf '\n' >> .aiops.env
                            # 일반 장애 진단과 배포/롤백 알림이 서로 다른 서버로 갈라지지 않도록
                            # Jenkins의 단일 Discord 웹훅을 최종값으로 강제한다.
                            sed -i '/^DISCORD_WEBHOOK_URL=/d' .aiops.env
                            printf '%s\n' "DISCORD_WEBHOOK_URL=$DISCORD_WEBHOOK_URL" >> .aiops.env
                            sed -i '/^DISCORD_ROLLBACK_WEBHOOK_URL=/d' .aiops.env
                            printf '%s\n' "DISCORD_ROLLBACK_WEBHOOK_URL=$DISCORD_ROLLBACK_WEBHOOK_URL" >> .aiops.env
                            # 승인 버튼은 Discord Application 봇 메시지에만 붙인다.
                            # 토큰은 Jenkins Secret text에서만 읽고, 권한 600 환경 파일에만 기록한다.
                            printf '%s\n' "DISCORD_BOT_TOKEN=$DISCORD_BOT_TOKEN" >> .aiops.env
                            # Discord 공개키는 서명 검증에만 쓰이며 비밀값이 아니다.
                            # 기존 설정에 오래된 키가 있어도 중복 해석하지 않도록 제거 후 하나만 쓴다.
                            sed -i '/^DISCORD_APPLICATION_PUBLIC_KEY=/d' .aiops.env
                            printf '%s\n' 'DISCORD_APPLICATION_PUBLIC_KEY=f78a2d188a90e25dc923433958654f822833f4924948822f3e8f740cacc9eb4e' >> .aiops.env
                            # Claude API 키도 Jenkins Secret text에서만 주입한다.
                            # 기존 base64 설정에 값이 있어도 중복되지 않도록 마지막 값을 하나로 고정한다.
                            sed -i '/^ANTHROPIC_API_KEY=/d' .aiops.env
                            printf '%s\n' "ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY" >> .aiops.env
                            cat > .ngrok.yml <<EOF
version: "3"
agent:
  authtoken: $NGROK_AUTHTOKEN
tunnels:
  discord-interactions:
    proto: http
    addr: aiops:8088
    domain: endpoint-13.invalid
EOF
                            chmod 600 .aiops.env
                            chmod 600 .ngrok.yml
                            scp -o StrictHostKeyChecking=accept-new .aiops.env "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}/${REPO_DIR}/.aiops.env"
                            scp -o StrictHostKeyChecking=accept-new .ngrok.yml "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}/${REPO_DIR}/.ngrok.yml"
                            scp -o StrictHostKeyChecking=accept-new "$AIOPS_SSH_KEY" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}/${REPO_DIR}/.aiops-ssh-key"
                            rm -f .aiops.env .ngrok.yml
                            ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                                "chmod 600 '${REMOTE_PATH}/${REPO_DIR}/.aiops.env' '${REMOTE_PATH}/${REPO_DIR}/.ngrok.yml' '${REMOTE_PATH}/${REPO_DIR}/.aiops-ssh-key'"
                        '''
                    }
                }
            }
        }

        stage('Deploy Backend') {
            steps {
                script {
                    env.DEPLOYMENT_CHANGED = 'true'
                    sshagent(credentials: ['deploy-key']) {
                        def candidateStatus = sh(
                            returnStatus: true,
                            script: "ssh -o StrictHostKeyChecking=accept-new ${REMOTE_USER}@${REMOTE_HOST} \"docker image inspect 'slotlock-backend-api:previous' >/dev/null 2>&1\""
                        )
                        env.ROLLBACK_CANDIDATE_AVAILABLE = candidateStatus == 0 ? 'true' : 'false'
                    }
                }
                sshagent(credentials: ['deploy-key']) {
                    sh '''#!/bin/bash
                        set -euo pipefail

                        ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                            "REMOTE_PATH='${REMOTE_PATH}' REPO_DIR='${REPO_DIR}' COMPOSE_PROJECT='${COMPOSE_PROJECT}' LEGACY_PROJECT='${LEGACY_PROJECT}' BUILD_NUMBER='${BUILD_NUMBER}' ROLLBACK_EXPERIMENT='${ROLLBACK_EXPERIMENT:-none}' bash -se" <<'ENDSSH'
                        set -euo pipefail
                        cd "$REMOTE_PATH/$REPO_DIR"
                        rm -f .deployment-change-build

                        if [ ! -f .env ]; then
                            echo "ERROR: $(pwd)/.env 가 없습니다. 서버에 먼저 생성하세요." >&2
                            exit 1
                        fi

                        # 레포 분리 전 프로젝트의 백엔드 컨테이너가 남아 있으면 같은 DB 볼륨·서비스 이름을 두 벌이 쓰게 되므로 먼저 제거
                        # (컨테이너만 지움. DB 볼륨은 이름을 유지해 새 프로젝트가 그대로 이어서 사용. web은 건드리지 않음)
                        for svc in no-show-worker api redis db; do
                            ids=$(docker ps -aq --filter "label=com.docker.compose.project=$LEGACY_PROJECT" --filter "label=com.docker.compose.service=$svc")
                            if [ -n "$ids" ]; then
                                echo "이전 프로젝트($LEGACY_PROJECT)의 $svc 컨테이너 제거"
                                docker stop $ids > /dev/null
                                docker rm $ids > /dev/null
                            fi
                        done

                        # 이전 HTTPS 직접 노출 실험 컨테이너는 ngrok 전환 시에만 제거한다.
                        docker compose -p "$COMPOSE_PROJECT" rm -sf aiops-https 2>/dev/null || true

                        # 빌드 없이 방금 load한 이미지로 기동. 변경이 없는 db/redis는 그대로 두고 api/no-show-worker만 새 이미지로 교체됨
                        # AIOps는 기본 dry-run 프로필로만 올린다. Docker socket은 별도 실험 compose 파일 없이는 마운트되지 않는다.
                        # 이 표식이 있어야만 실패 후 롤백 버튼을 보낸다. SSH/설정 오류처럼 실제 교체 전 실패는 제외한다.
                        printf '%s\n' "$BUILD_NUMBER" > .deployment-change-build
                        docker compose -p "$COMPOSE_PROJECT" --profile aiops up -d --no-build --pull missing
                        docker compose -p "$COMPOSE_PROJECT" ps
                        # 터널 장애 시 외부 주소가 offline으로만 보이므로, 비밀값을 출력하지 않는
                        # ngrok 상태 로그를 남겨 원인을 즉시 확인할 수 있게 한다.
                        docker compose -p "$COMPOSE_PROJECT" logs aiops-ngrok --tail=100 || true
                        # Discord가 endpoint를 검증할 때의 HTTP 상태(401/500 등)도 함께 남긴다.
                        docker compose -p "$COMPOSE_PROJECT" logs aiops --tail=100 || true

                        # 명시적으로 선택한 경우에만 실제 배포 실패를 재현한다. API만 멈추며,
                        # Discord 승인이 없거나 Jenkins 연결이 끊겨도 3분 뒤 현재 배포를 다시 기동한다.
                        if [ "${ROLLBACK_EXPERIMENT:-none}" = "controlled_health_failure" ]; then
                            nohup bash -c "sleep 180; cd '$REMOTE_PATH/$REPO_DIR' && docker compose -p '$COMPOSE_PROJECT' up -d --no-build api no-show-worker" \
                                >/tmp/slotlock-rollback-watchdog.log 2>&1 </dev/null &
                            docker compose -p "$COMPOSE_PROJECT" stop api
                            echo "통제된 배포 헬스 실패 재현: API 중지, 3분 자동 복구 안전장치 활성화" >&2
                            exit 42
                        fi

                        # 교체되고 남은 이전 이미지 정리
                        docker image prune -f > /dev/null

                        # 헬스 체크
                        for i in $(seq 1 10); do
                            if curl -fsS http://localhost:8000/health > /dev/null; then
                                rm -f .deployment-change-build
                                echo "Backend is up"; exit 0
                            fi
                            sleep 3
                        done
                        echo "Backend health check failed" >&2
                        docker compose -p "$COMPOSE_PROJECT" logs api --tail=50
                        exit 1
ENDSSH
                    '''
                }
                script {
                    env.DEPLOYMENT_SUCCEEDED = 'true'
                }
            }
        }

        stage('AIOps Experiment') {
            when {
                expression { params.AIOPS_EXPERIMENT != 'none' }
            }
            steps {
                script {
                    runAIOpsExperiment(params.AIOPS_EXPERIMENT)
                }
            }
        }
    }

    post {
        always {
            sh 'docker compose -p "$CI_PROJECT" $CI_FILES down -v || true'
            // Jenkins 서버 워크스페이스에 비밀값이 남지 않도록 .env 삭제
            sh 'rm -f .env .aiops.env .ngrok.yml'
            sh 'docker image prune -f || true'
        }
        success {
            echo "빌드 성공: #${env.BUILD_NUMBER} (commit ${env.GIT_COMMIT})"
            script {
                if (env.DEPLOY_NOTIFICATIONS_ENABLED == 'true') {
                    sendDiscord('배포 성공', 3066993)
                }
            }
        }
        failure {
            echo "빌드 실패: #${env.BUILD_NUMBER}"
            script {
                // 실험 단계 실패는 이미 성공한 배포의 회귀가 아니므로 롤백 버튼을 보내지 않는다.
                // 실패 뒤 단계 내부 상태값은 Jenkins가 초기화할 수 있으므로, 서버에 실제 교체 직전
                // 기록한 현재 빌드 표식만을 최종 기준으로 삼는다. 사전 단계 실패에는 표식이 없다.
                if (env.DEPLOYMENT_SUCCEEDED != 'true' && deploymentChangeReachedServer()) {
                    sendAIOpsDeploymentFailure()
                }
                if (env.DEPLOY_NOTIFICATIONS_ENABLED == 'true') {
                    sendDiscord('배포 실패', 15158332)
                }
            }
        }
        aborted {
            script {
                if (env.DEPLOY_NOTIFICATIONS_ENABLED == 'true') {
                    sendDiscord('배포 중단', 9807270)
                }
            }
        }
    }
}

// 현재 빌드가 서버에서 실제 컨테이너 교체 직전까지 도달했는지 확인한다.
// 확인한 표식은 즉시 소비해 같은 실패가 중복 알림으로 이어지지 않게 한다.
def deploymentChangeReachedServer() {
    def status = 1
    try {
        sshagent(credentials: ['deploy-key']) {
            status = sh(
                returnStatus: true,
                script: '''#!/bin/bash
                    ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                        'marker="$1"; expected="$2"; actual=$(cat "$marker" 2>/dev/null || true); if [ "$actual" = "$expected" ]; then rm -f "$marker"; exit 0; fi; exit 1' \
                        sh "${REMOTE_PATH}/${REPO_DIR}/.deployment-change-build" "${BUILD_NUMBER}"
                '''
            )
        }
    } catch (err) {
        echo "실제 배포 변경 여부를 확인하지 못했습니다: ${err.getMessage()}"
        return false
    }
    return status == 0
}

// 기본 비활성화된 실제 셀프힐링 실험. 허용 목록 밖의 서비스는 절대 조작하지 않는다.
// 웹훅 처리가 실패하거나 Jenkins가 중단되어도 EXIT trap이 중지한 서비스를 다시 기동한다.
def runAIOpsExperiment(String scenario) {
    def experiment = [
        worker_down: [service: 'no-show-worker', diagnosis: 'worker_down'],
        api_down: [service: 'api', diagnosis: 'process_down'],
    ][scenario]
    if (!experiment) {
        error("허용되지 않은 AIOps 실험: ${scenario}")
    }

    sshagent(credentials: ['deploy-key']) {
        withCredentials([
            string(credentialsId: 'slotlock-aiops-env-b64', variable: 'AIOPS_ENV_B64')
        ]) {
            withEnv([
                "EXPERIMENT_SCENARIO=${scenario}",
                "EXPERIMENT_SERVICE=${experiment.service}",
                "EXPECTED_DIAGNOSIS=${experiment.diagnosis}",
            ]) {
                sh '''#!/bin/bash
                    set -euo pipefail
                    set +x

                    event_token=$(printf '%s' "$AIOPS_ENV_B64" | base64 -d | sed -n 's/^AIOPS_WEBHOOK_TOKEN=//p' | head -n 1)
                    if [ -z "$event_token" ]; then
                        echo "AIOps 실험 중단: 웹훅 토큰 없음" >&2
                        exit 1
                    fi

                    SSH_OPTS="-o StrictHostKeyChecking=accept-new"
                    remote="${REMOTE_USER}@${REMOTE_HOST}"
                    workdir="${REMOTE_PATH}/${REPO_DIR}"

                    restore_service() {
                        ssh $SSH_OPTS "$remote" \
                            "cd '$workdir' && docker compose -p '$COMPOSE_PROJECT' up -d --no-build '$EXPERIMENT_SERVICE'" \
                            >/dev/null 2>&1 || true
                    }
                    trap restore_service EXIT

                    echo "AIOps 실험 시작: $EXPERIMENT_SCENARIO"
                    ssh $SSH_OPTS "$remote" \
                        "cd '$workdir' && docker compose -p '$COMPOSE_PROJECT' stop '$EXPERIMENT_SERVICE'"

                    payload=$(printf '{"status":"firing","alerts":[{"status":"firing","labels":{"alertname":"AIOpsExperiment-%s"}}]}' "$EXPERIMENT_SCENARIO")
                    response=$(curl --fail --silent --show-error --max-time 45 \
                        -H "Authorization: Bearer $event_token" \
                        -H 'Content-Type: application/json' \
                        -d "$payload" \
                        'http://192.0.2.5:8088/webhook')

                    # grep -q 파이프는 pipefail 환경에서 앞쪽 printf가 SIGPIPE를 받아
                    # 일치한 응답도 실패로 오판할 수 있다. 이미지 안의 검증기로 JSON을 구조적으로 확인한다.
                    if ! validation=$(docker run --rm -i --entrypoint python \
                        slotlock-aiops:latest /app/validate_experiment.py "$EXPECTED_DIAGNOSIS" \
                        <<<"$response"); then
                        echo "AIOps 실험 검증 실패: $validation" >&2
                        exit 1
                    fi
                    echo "AIOps 응답 검증: $validation"

                    for i in $(seq 1 20); do
                        if ssh $SSH_OPTS "$remote" \
                            "cd '$workdir' && docker compose -p '$COMPOSE_PROJECT' ps --status running --services | grep -qx '$EXPERIMENT_SERVICE'"; then
                            if [ "$EXPERIMENT_SERVICE" != "api" ] || \
                               ssh $SSH_OPTS "$remote" 'curl -fsS http://localhost:8000/health >/dev/null'; then
                                trap - EXIT
                                echo "AIOps 실험 성공: $EXPERIMENT_SCENARIO 자동 복구 확인"
                                exit 0
                            fi
                        fi
                        sleep 2
                    done

                    echo "AIOps 실험 실패: 제한 시간 안에 서비스가 정상화되지 않음" >&2
                    exit 1
                '''
            }
        }
    }
}

// Jenkins의 실제 배포 반영 실패만 AIOps에 전달한다.
// 테스트/체크아웃 실패에는 롤백 버튼을 만들지 않는다.
def sendAIOpsDeploymentFailure() {
    try {
        // 실패한 단계에서 설정한 env 값은 Declarative post 진입 시 초기화될 수 있다.
        // 이미 deploymentChangeReachedServer()가 현재 빌드 표식을 검증한 뒤에만 이 함수가
        // 호출되므로, 여기서는 서버에 직전 이미지가 실제 존재하는지를 다시 확인한다.
        def rollbackCandidateAvailable = false
        sshagent(credentials: ['deploy-key']) {
            rollbackCandidateAvailable = sh(
                returnStatus: true,
                script: "ssh -o StrictHostKeyChecking=accept-new ${REMOTE_USER}@${REMOTE_HOST} \"docker image inspect 'slotlock-backend-api:previous' >/dev/null 2>&1\""
            ) == 0
        }
        withCredentials([
            string(credentialsId: 'slotlock-aiops-env-b64', variable: 'AIOPS_ENV_B64')
        ]) {
            withEnv([
                "AIOPS_EVENT_JOB=${env.JOB_NAME}",
                "AIOPS_EVENT_BUILD=${env.BUILD_NUMBER}",
                "AIOPS_EVENT_COMMIT=${env.GIT_COMMIT ?: ''}",
                "AIOPS_ROLLBACK_ELIGIBLE=${rollbackCandidateAvailable ? 'true' : 'false'}"
            ]) {
                sh '''#!/bin/bash
                    set +x
                    event_token=$(printf '%s' "$AIOPS_ENV_B64" | base64 -d | sed -n 's/^AIOPS_WEBHOOK_TOKEN=//p' | head -n 1)
                    if [ -z "$event_token" ]; then
                        echo "AIOps 배포 실패 알림을 건너뜁니다: 토큰 없음"
                        exit 0
                    fi
                    curl --fail --silent --show-error --max-time 10 \\
                        -H "Authorization: Bearer $event_token" \\
                        -H 'Content-Type: application/json' \\
                        -d "{\\"status\\":\\"failed\\",\\"job\\":\\"$AIOPS_EVENT_JOB\\",\\"build_number\\":\\"$AIOPS_EVENT_BUILD\\",\\"commit\\":\\"$AIOPS_EVENT_COMMIT\\",\\"stage\\":\\"Deploy Backend\\",\\"deployment_changed\\":true,\\"rollback_eligible\\":$AIOPS_ROLLBACK_ELIGIBLE}" \\
                        'http://192.0.2.5:8088/deployment-event' \\
                        || echo "AIOps 배포 실패 알림 전송에 실패했습니다."
                '''
            }
        }
    } catch (err) {
        echo "AIOps 배포 실패 알림을 건너뜁니다: ${err.getMessage()}"
    }
}

// Discord 알림 전송. 크리덴셜(slotlock-dev-backend-discord-webhook, Secret text)이 없거나 전송이 실패해도
// 배포 결과(SUCCESS/FAILURE)가 바뀌지 않도록 예외를 삼킨다.
def sendDiscord(String status, int color) {
    try {
        withCredentials([
            string(
                credentialsId: 'slotlock-dev-backend-discord-webhook',
                variable: 'DISCORD_WEBHOOK_URL'
            )
        ]) {
            sh """#!/bin/bash
                set +x

                curl --fail --silent --show-error \\
                    -H 'Content-Type: application/json' \\
                    -d '{
                        "embeds": [{
                            "title": "SlotLock ${status}",
                            "color": ${color},
                            "fields": [
                                {
                                    "name": "Job",
                                    "value": "${env.JOB_NAME} #${env.BUILD_NUMBER}",
                                    "inline": true
                                },
                                {
                                    "name": "Branch",
                                    "value": "${env.BRANCH_NAME ?: 'develop'}",
                                    "inline": true
                                }
                            ],
                            "url": "${env.BUILD_URL}"
                        }]
                    }' \\
                    "\$DISCORD_WEBHOOK_URL" \\
                    || echo "Discord 알림 전송에 실패했습니다."
            """
        }
    } catch (err) {
        echo "Discord 알림을 건너뜁니다: ${err.getMessage()}"
    }
}
