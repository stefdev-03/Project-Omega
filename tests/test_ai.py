"""T10: AI diagnosis. The Claude API is always mocked here."""
import json
import threading
from types import SimpleNamespace as NS

import anthropic
import pytest

from omega import ai, store
from omega.checks import FakeProbes
from omega.watchdog import Watchdog

GOOD = {"what_happened": "The shop stopped.", "likely_cause": "It was killed.",
        "action_taken": "The app was restarted.", "prevention_tip": "Read the log.", "severity": "medium"}


def incident(**kw):
    return {**ai.SAMPLE_INCIDENT, **kw}


def answer(text, stop_reason="end_turn"):
    return NS(stop_reason=stop_reason, content=[NS(type="thinking", thinking=""), NS(type="text", text=text)])


@pytest.fixture
def api(monkeypatch):
    """Replaces anthropic.Anthropic. Set api.result to a response or an exception."""
    fake = NS(result=answer(json.dumps(GOOD)), requests=[], client_args=None)

    def create(**kw):
        fake.requests.append(kw)
        if isinstance(fake.result, Exception):
            raise fake.result
        return fake.result

    def client(**kw):
        fake.client_args = kw
        return NS(beta=NS(messages=NS(create=create)))

    monkeypatch.setattr(anthropic, "Anthropic", client)
    return fake


# ---------------------------------------------------------------- templates

@pytest.mark.parametrize("ftype", store.FAILURE_TYPES)
@pytest.mark.parametrize("status", store.INCIDENT_STATUSES)
def test_every_failure_type_has_a_complete_template(ftype, status):
    d = ai.template(incident(failure_type=ftype, status=status))
    assert set(d) == set(store.DIAGNOSIS_FIELDS)
    assert all(d.values()) and "{" not in "".join(d.values())
    assert d["severity"] in store.SEVERITIES


def test_template_describes_the_actions_and_the_outcome():
    actions = [{"action": "app_restart", "ok": False, "at": 1}, {"action": "container_restart", "ok": True, "at": 2}]
    d = ai.template(incident(actions=actions))
    assert d["action_taken"] == ("The watchdog restarted the app (failed), then restarted the container."
                                 " The container was healthy again after 11 seconds.")
    d = ai.template(incident(actions=actions, status="needs_human", recovered_at=None))
    assert "a person has to look" in d["action_taken"] and d["severity"] == "high"


# ---------------------------------------------------------------- masking + prompt

@pytest.mark.parametrize("text", [
    "password=hunter2", "DB_PASSWORD=hunter2", "password: hunter2", '{"password": "hunter2"}', "pwd='hunter2'",
    "api_key=hunter2", "API-KEY: hunter2", "token=hunter2", "SHOP_SECRET=hunter2", 'secret_key = "my hunter2 x"',
    "postgresql://omega:hunter2@10.10.10.20/omega", "Authorization: Bearer hunter2", "using sk-ant-hunter2-abcdef",
    "CREATE USER omega WITH PASSWORD 'hunter2';", "psql --password hunter2", "passphrase=hunter2",
    "Set-Cookie: session=hunter2",
])
def test_secrets_are_masked(text):
    masked = ai.mask_secrets(f"before {text} after")
    assert "hunter2" not in masked and "***" in masked
    assert masked.startswith("before ") and masked.endswith(" after")


def test_a_quoted_secret_with_its_closing_quote_cut_off_is_masked():
    assert ai.mask_secrets('password="hunter2 hunter2\nnext line') == "password=***\nnext line"


@pytest.mark.parametrize("line", [
    "10:00 web shop[12]: GET http://10.10.10.10:8080/health 200, duplicate key value violates constraint",
    'FATAL:  password authentication failed for user "omega"',
    "DETAIL:  Key (id)=(3) already exists.",
])
def test_normal_log_lines_are_not_changed(line):
    assert ai.mask_secrets(line) == line


def test_prompt_has_the_facts_and_only_the_newest_masked_logs():
    logs = "\n".join(f"line{i}" for i in range(150)) + "\ntoken=hunter2\n" + "x" * 5000
    p = ai.build_prompt(incident(logs=logs), max_log_lines=100)
    for part in ("Container: web", "Failure type: crash", "Time to detect: 3.0 s", "Time to recover: 11.0 s",
                 "Downtime: 17.0 s", "app_restart: ok", "line149"):
        assert part in p
    assert "line51\n" not in p and "line52\n" in p       # 98 lines + token + the long one
    assert "hunter2" not in p and "x" * 501 not in p


def test_prompt_works_without_logs_actions_or_recovery():
    p = ai.build_prompt(incident(logs=None, actions=[], status="needs_human", recovered_at=None))
    assert "(no logs available)" in p and "- none" in p and "Time to recover: unknown" in p


# ---------------------------------------------------------------- the API path

def test_ai_answer_is_used(api, cfg):
    assert ai.diagnose(incident(), cfg) == (GOOD, "ai")
    assert api.client_args == {"timeout": 20, "max_retries": 0}
    req = api.requests[0]
    assert req["model"] == cfg["ai"]["model"]
    assert req["output_config"]["format"] == {"type": "json_schema", "schema": ai.SCHEMA}


@pytest.mark.parametrize("result", [
    answer("not json"),
    answer("[]"),
    answer(json.dumps({**GOOD, "severity": "huge"})),
    answer(json.dumps({**GOOD, "likely_cause": " "})),
    answer(json.dumps({k: v for k, v in GOOD.items() if k != "prevention_tip"})),
    answer(json.dumps(GOOD), stop_reason="max_tokens"),
    answer(json.dumps(GOOD), stop_reason="refusal"),
    NS(stop_reason="end_turn", content=[]),
    RuntimeError("no network"),
])
def test_any_problem_falls_back_to_the_template(api, cfg, capsys, result):
    api.result = result
    inc = incident()
    assert ai.diagnose(inc, cfg) == (ai.template(inc), "template")
    assert "[AI] using the template" in capsys.readouterr().out


def test_missing_credentials_fall_back_to_the_template(cfg, monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))            # no saved sign-in
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")       # and never the real API
    assert ai.diagnose(incident(), cfg)[1] == "template"


def test_without_a_key_the_log_line_is_short(api, cfg, capsys):
    api.result = TypeError("Could not resolve authentication method. Expected one of api_key, auth_token, ...")
    assert ai.diagnose(incident(), cfg)[1] == "template"
    assert capsys.readouterr().out.strip().endswith("[AI] using the template: no API key set")


def test_disabled_ai_makes_no_call(api, cfg):
    cfg["ai"]["enabled"] = False
    assert ai.diagnose(incident(), cfg)[1] == "template"
    assert api.requests == []


# ---------------------------------------------------------------- background thread

def test_async_returns_at_once_and_saves(db, cfg, monkeypatch):
    release = threading.Event()

    def slow(inc, ai_cfg):
        release.wait(5)
        return GOOD

    monkeypatch.setattr(ai, "ask_model", slow)
    iid = db.open_incident("web", "crash")
    t = ai.diagnose_async(iid, cfg)
    assert t.daemon and db.get_diagnosis(iid) is None    # still waiting for the "AI"
    release.set()
    t.join(5)
    saved = db.get_diagnosis(iid)
    assert saved["source"] == "ai" and saved["what_happened"] == GOOD["what_happened"]


def test_async_with_unknown_incident_does_not_raise(db, cfg, capsys):
    ai.diagnose_async(999, cfg).join(5)
    assert "999 not found" in capsys.readouterr().out


def test_watchdog_uses_it_end_to_end(db, cfg, lxd, api):
    now = [1000.0]

    def sleep(s):
        now[0] += s

    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=lambda: now[0], sleep=sleep, spawn=lambda fn: fn())
    w.start()
    lxd.crash_app("web")
    for _ in range(3):
        w.tick()
        sleep(3)
    for t in threading.enumerate():
        if t.name.startswith("ai-"):
            t.join(5)
    inc = db.list_incidents(1)[0]
    assert inc["status"] == "recovered" and inc["diagnosis"]["source"] == "ai"
