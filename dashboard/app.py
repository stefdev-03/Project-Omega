"""Dashboard Flask app.

Owned by tasks T12 (API) and T13 (page). Contract: PLAN.md §10.
This placeholder only proves the wiring works; T12 replaces it.
"""
from flask import Flask

from omega import config, store


def create_app(cfg: dict | None = None) -> Flask:
    cfg = cfg or config.load()
    store.init_db(cfg["db_path"])
    app = Flask(__name__)
    app.config["OMEGA"] = cfg

    @app.get("/")
    def index():
        return "Omega dashboard: not implemented yet (tasks T12, T13)"

    return app
