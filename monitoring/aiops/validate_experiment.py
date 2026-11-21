"""Validate the small, server-generated result used by Jenkins experiments."""
import json
import re
import sys


SAFE_VALUE = re.compile(r"^[a-z0-9_]+$")


def validate(payload: dict, expected_diagnosis: str) -> tuple[bool, str]:
    diagnosis = payload.get("diagnosis")
    remediation = payload.get("remediation")
    actual_diagnosis = diagnosis.get("kind") if isinstance(diagnosis, dict) else None
    remediation_status = remediation.get("status") if isinstance(remediation, dict) else None

    if actual_diagnosis != expected_diagnosis:
        return False, f"expected={expected_diagnosis} actual={_safe(actual_diagnosis)}"
    if remediation_status != "executed":
        return False, f"diagnosis={expected_diagnosis} remediation={_safe(remediation_status)}"
    return True, f"diagnosis={expected_diagnosis} remediation=executed"


def _safe(value) -> str:
    text = str(value or "missing")
    return text if SAFE_VALUE.fullmatch(text) else "invalid"


def main() -> int:
    if len(sys.argv) != 2 or not SAFE_VALUE.fullmatch(sys.argv[1]):
        print("invalid expected diagnosis")
        return 2
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError):
        print("invalid webhook json")
        return 2

    valid, message = validate(payload, sys.argv[1])
    print(message)
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
