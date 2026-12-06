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
            description: '기본값은 실험 안 함. 통제 실험은 새 이미지 기동 후 스모크 실패를 모의해 승인 없는 롤백을 검증합니다.'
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

                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES exec -T db \\
                        psql -v ON_ERROR_STOP=1 -U slotlock -d slotlock -c "CREATE DATABASE slotlock_migration_test"

                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES exec -T api sh -c '
                        pip install --no-cache-dir python-dotenv "coverage==7.6.10" &&
                        printf "[run]\\nrelative_files = True\\ninclude = app/*,alembic/*\\n" > /tmp/slotlock-coveragerc &&
                        export COVERAGE_RCFILE=/tmp/slotlock-coveragerc &&
                        DATABASE_URL="${DATABASE_URL%/slotlock}/slotlock_migration_test" coverage run -m alembic upgrade head &&
                        TEST_DATABASE_URL="${DATABASE_URL%/slotlock}/slotlock_test" coverage run --append -m pytest -v &&
                        coverage xml -o /tmp/slotlock-coverage.xml
                    '
                    docker compose -p "$CI_PROJECT" --env-file .env $CI_FILES cp \\
                        api:/tmp/slotlock-coverage.xml .sonar-coverage.xml
                '''
            }
        }

        stage('Test AIOps Rules') {
            steps {
                // AIOps 컨테이너와 같은 Python 3.12 환경에서 알림·롤백 분기 규칙을 검증한다.
                // pytest는 운영 이미지에 넣지 않고 CI 컨테이너 실행 때만 설치한다.
                sh '''#!/bin/bash
                    set -euo pipefail
                    docker run --rm --entrypoint sh \\
                        --mount "type=bind,source=$PWD/monitoring/aiops,target=/analysis/monitoring/aiops,readonly" \\
                        --workdir /analysis "$AIOPS_IMAGE" -ec '
                        pip install --no-cache-dir "pytest==8.3.4" "coverage==7.6.10" >&2
                        printf "[run]\\nrelative_files = True\\ninclude = monitoring/aiops/*\\nomit = monitoring/aiops/test_*.py\\n" > /tmp/aiops-coveragerc
                        export COVERAGE_RCFILE=/tmp/aiops-coveragerc COVERAGE_FILE=/tmp/.coverage
                        export PYTHONDONTWRITEBYTECODE=1
                        coverage run -m pytest -q -p no:cacheprovider monitoring/aiops >&2
                        coverage xml -o /tmp/aiops-coverage.xml >&2
                        cat /tmp/aiops-coverage.xml
                    ' > .sonar-aiops-coverage.xml
                '''
            }
        }

        stage('SonarQube Analysis') {
            steps {
                script {
                    def scannerHome = tool 'SonarScanner'
                    withSonarQubeEnv('sonarqube') {
                        withEnv(["SONAR_SCANNER_HOME=${scannerHome}"]) {
                            sh '''
                                "$SONAR_SCANNER_HOME/bin/sonar-scanner" \\
                                    -Dsonar.projectKey=slotlock-backend-dev \\
                                    -Dsonar.python.version=3.12 \\
                                    -Dsonar.python.coverage.reportPaths=.sonar-coverage.xml,.sonar-aiops-coverage.xml \\
                                    -Dsonar.sources=app,alembic,scripts,monitoring/aiops \\
                                    -Dsonar.exclusions=monitoring/aiops/test_*.py \\
                                    -Dsonar.tests=tests,monitoring/aiops \\
                                    -Dsonar.test.inclusions=tests/**/*.py,monitoring/aiops/test_*.py
                            '''
                        }
                    }
                }
            }
        }

        stage('Mark rollback experiment image') {
            when {
                expression { params.ROLLBACK_EXPERIMENT == 'controlled_health_failure' }
            }
            steps {
                sh '''#!/bin/bash
                    set -euo pipefail
                    # Keep the tested application layers and give this experiment a distinct image ID.
                    docker build --pull=false --tag "$IMAGE" --label "org.slotlock.rollback-experiment=$BUILD_NUMBER" - <<EOF
FROM $IMAGE
EOF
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
                        scp $SSH_OPTS deploy/dev/deploy.sh "${REMOTE_USER}@${REMOTE_HOST}:$R/scripts/deploy-dev.sh"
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
                            sed -Ei '/^DISCORD_(ROLLBACK_WEBHOOK_URL|ROLLBACK_BUTTONS|BOT_TOKEN|APPLICATION_PUBLIC_KEY|ROLLBACK_USER_IDS)=/d' .aiops.env
                            printf '%s\n' 'DISCORD_ROLLBACK_BUTTONS=false' >> .aiops.env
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
                    int status
                    sshagent(credentials: ['deploy-key']) {
                        status = sh(returnStatus: true, script: '''#!/bin/bash
                        set -euo pipefail

                        ssh -o StrictHostKeyChecking=accept-new "${REMOTE_USER}@${REMOTE_HOST}" \
                            "REMOTE_PATH='${REMOTE_PATH}' REPO_DIR='${REPO_DIR}' COMPOSE_PROJECT='${COMPOSE_PROJECT}' LEGACY_PROJECT='${LEGACY_PROJECT}' IMAGE='${IMAGE}' ROLLBACK_EXPERIMENT='${ROLLBACK_EXPERIMENT:-none}' bash -se" <<'ENDSSH'
                        set -euo pipefail
                        cd "$REMOTE_PATH/$REPO_DIR"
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

                        bash scripts/deploy-dev.sh
ENDSSH
                        ''')
                    }
                    if (status != 0) {
                        def result = [220: 'restored', 221: 'failed', 222: 'no_previous',
                                      223: 'dependency_unavailable', 224: 'migration_unverified'][status]
                        if (result) {
                            sendAIOpsDeploymentFailure(result)
                        }
                        error("DEV deployment failed (exit ${status}).")
                    }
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
            sh 'rm -f .env .aiops.env .ngrok.yml .sonar-coverage.xml .sonar-aiops-coverage.xml'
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

// 새 버전 기동 이후 스모크 실패 결과만 팀 장애 채널에 전달한다.
def sendAIOpsDeploymentFailure(String result) {
    try {
        withCredentials([
            string(credentialsId: 'slotlock-aiops-env-b64', variable: 'AIOPS_ENV_B64')
        ]) {
            withEnv([
                "AIOPS_EVENT_JOB=${env.JOB_NAME}",
                "AIOPS_EVENT_BUILD=${env.BUILD_NUMBER}",
                "AIOPS_EVENT_COMMIT=${env.GIT_COMMIT ?: ''}",
                "AIOPS_ROLLBACK_RESULT=${result}"
            ]) {
                sh '''#!/bin/bash
                    set +x
                    event_token=$(printf '%s' "$AIOPS_ENV_B64" | base64 -d | sed -n 's/^AIOPS_WEBHOOK_TOKEN=//p' | head -n 1)
                    if [ -z "$event_token" ]; then
                        echo "AIOps 배포 실패 알림을 건너뜁니다: 토큰 없음"
                        exit 0
                    fi
                    curl --fail --silent --show-error --max-time 25 \\
                        -H "Authorization: Bearer $event_token" \\
                        -H 'Content-Type: application/json' \\
                        -d "{\\"status\\":\\"failed\\",\\"job\\":\\"$AIOPS_EVENT_JOB\\",\\"build_number\\":\\"$AIOPS_EVENT_BUILD\\",\\"commit\\":\\"$AIOPS_EVENT_COMMIT\\",\\"stage\\":\\"Deploy Backend\\",\\"deployment_changed\\":true,\\"rollback_eligible\\":false,\\"rollback_result\\":\\"$AIOPS_ROLLBACK_RESULT\\"}" \\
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
