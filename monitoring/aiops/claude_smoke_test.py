"""Smoke-test Claude with fictional metrics only."""
import json
import os
import urllib.error
import urllib.request


def main():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is required.")
    payload = {
        "model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5"),
        "max_tokens": 400,
        "system": "한국어 평문으로 350자 이내 작성해. 관측은 최대 2줄, 원인 후보는 최대 2개, 다음 확인은 최대 3개. 세 항목을 모두 작성하고 표나 이모지는 쓰지 마. 근거 없이 원인에 순위를 매기거나 입력에 없는 구성 요소를 가정하지 마.",
        "messages": [{
            "role": "user",
            "content": "가상 데이터: 최근 5분 예약 조회 120건, p95 850ms, 5xx 9건. 직전 구간 p95 100ms.",
        }],
    }
    request = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(payload).encode(),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
            parts = result["content"]
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Claude API HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError):
        raise SystemExit("Claude API connection failed or timed out.") from None
    summary = "\n".join(part["text"] for part in parts if part["type"] == "text")
    if not summary.strip():
        raise SystemExit("Claude returned no text.")
    if result.get("stop_reason") != "end_turn":
        raise SystemExit(f"Claude 응답 미완료 (stop_reason={result.get('stop_reason')})")
    print(summary)


if __name__ == "__main__":
    main()
