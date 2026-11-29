#!/usr/bin/env bash
# PROD(deploy-node-4) 롤백: 직전 릴리스($root/previous)를 대기 색으로 다시 올리고 트래픽을 넘긴다.
# 사용: bash "$root/current/rollback.sh" <root>
#
#  - 관찰 구간 중이면 직전 색이 아직 떠 있으므로 기동 없이 스모크 테스트 후 바로 전환된다.
#  - finalize.sh로 이미 멈춘 뒤라면 직전 색을 다시 띄운 뒤 전환한다.
#  - DB 스키마는 되돌리지 않는다 (SKIP_MIGRATION=1). 구 버전 코드로 alembic upgrade를
#    실행하면 DB가 더 새 리비전이라 실패하기 때문이다.
#  - 롤백 후 previous는 방금 내린 릴리스를 가리킨다. 다시 rollback 하면 그 릴리스로 돌아간다.
set -euo pipefail

root=${1:?Set the prod root directory}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)

previous=$(readlink -f "$root/previous" || true)
if [[ -z $previous || ! -d $previous ]]; then
    echo "되돌릴 직전 릴리스가 없습니다." >&2
    exit 1
fi

echo "현재: $(basename "$(readlink -f "$root/current")") → 롤백 대상: $(basename "$previous")"
cat "$previous/release.env"

SKIP_MIGRATION=1 exec bash "$here/deploy.sh" "$root" "$previous"
