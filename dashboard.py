"""Entry point: python3 dashboard.py (see dashboard/app.py)."""
from dashboard.app import create_app

if __name__ == "__main__":
    app = create_app()
    cfg = app.config["OMEGA"]["dashboard"]
    app.run(host=cfg["host"], port=cfg["port"])
