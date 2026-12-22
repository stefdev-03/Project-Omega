"""T13: the dashboard page and its sample data. How it looks and behaves is checked by hand in a browser."""
import json
import re

import pytest

from dashboard.app import ROOT, create_app
from omega.simulate import FAILURES

STATIC = ROOT / "dashboard" / "static"


@pytest.fixture
def client(cfg, db):
    return create_app(cfg).test_client()


def sample(name):
    return json.loads((STATIC / "sample" / f"{name}.json").read_text(encoding="utf-8"))


def test_page_is_served_from_any_folder(client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    html = client.get("/").get_data(as_text=True)
    assert "<title>Ωmega dashboard</title>" in html


def test_local_files_the_page_links_to_exist(client):
    html = client.get("/").get_data(as_text=True)
    links = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
    assert len(links) == 2   # style.css and app.js
    for link in links + ["/static/fonts/archivo.woff2"]:
        assert client.get(link).status_code == 200


def test_every_failure_has_a_button():
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    block = re.search(r"const TRIGGERS = \[(.*?)\n\];", script, re.S).group(1)
    buttons = re.findall(r'\["(\w+)", "[^"]+", "(\w+)"\]', block)
    assert sorted(buttons) == sorted((name, target) for name, (target, _, _) in FAILURES.items())


def test_sample_data_has_the_same_shape_as_the_api(client, db):
    incident = db.open_incident("web", "crash", 100.0)
    db.save_diagnosis(incident, {"what_happened": "", "likely_cause": "", "action_taken": "",
                                 "prevention_tip": "", "severity": "low"}, "template")
    status = client.get("/api/status").get_json()
    assert sample("status").keys() == status.keys()
    assert sample("status")["containers"].keys() == status["containers"].keys()
    assert sample("status")["watchdog"].keys() == status["watchdog"].keys()
    real = client.get("/api/incidents").get_json()[0]
    for item in sample("incidents"):
        assert item.keys() == real.keys()
        assert item["diagnosis"] is None or item["diagnosis"].keys() == real["diagnosis"].keys()
    summary = client.get("/api/summary").get_json()
    assert sample("summary").keys() == summary.keys()
    assert sample("summary")["by_type"]["crash"].keys() == summary["by_type"]["crash"].keys()
