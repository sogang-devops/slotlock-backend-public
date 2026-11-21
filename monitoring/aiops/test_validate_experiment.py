import io
import json
import sys

from validate_experiment import main, validate


def test_validate_accepts_expected_executed_result():
    valid, message = validate(
        {"diagnosis": {"kind": "worker_down"}, "remediation": {"status": "executed"}},
        "worker_down",
    )

    assert valid is True
    assert message == "diagnosis=worker_down remediation=executed"


def test_validate_rejects_wrong_diagnosis():
    valid, message = validate(
        {"diagnosis": {"kind": "monitoring_unreachable"}, "remediation": {"status": "skipped"}},
        "worker_down",
    )

    assert valid is False
    assert message == "expected=worker_down actual=monitoring_unreachable"


def test_main_parses_formatted_json_without_string_matching(monkeypatch, capsys):
    payload = json.dumps(
        {"diagnosis": {"kind": "process_down"}, "remediation": {"status": "executed"}},
        indent=2,
    )
    monkeypatch.setattr(sys, "argv", ["validate_experiment.py", "process_down"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))

    assert main() == 0
    assert capsys.readouterr().out.strip() == "diagnosis=process_down remediation=executed"
