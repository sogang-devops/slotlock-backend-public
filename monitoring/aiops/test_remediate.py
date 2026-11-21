from types import SimpleNamespace

from remediate import choose


def diagnosis(kind, confidence="높음"):
    return SimpleNamespace(kind=kind, confidence=confidence)


def test_hang_is_a_preapproved_restart(monkeypatch):
    monkeypatch.delenv("SELF_HEAL_MIN_CONFIDENCE", raising=False)
    plan = choose(diagnosis("hang", "중간"))
    assert (plan.status, plan.action, plan.service) == ("planned", "restart", "api")


def test_dependency_is_opt_in(monkeypatch):
    monkeypatch.delenv("SELF_HEAL_ALLOW_DEPENDENCIES", raising=False)
    assert choose(diagnosis("dependency_down")).status == "skipped"
    monkeypatch.setenv("SELF_HEAL_ALLOW_DEPENDENCIES", "true")
    assert choose(diagnosis("dependency_down")).service == "db,redis"


def test_low_confidence_is_not_auto_remediated():
    assert choose(diagnosis("hang", "낮음")).status == "skipped"


def test_unknown_kind_is_not_auto_remediated():
    assert choose(diagnosis("service_degraded")).status == "skipped"
