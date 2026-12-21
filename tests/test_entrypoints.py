from dashboard.app import create_app


def test_dashboard_placeholder_serves(cfg):
    app = create_app(cfg)
    assert app.test_client().get("/").status_code == 200


def test_stub_mains_exit_nonzero():
    from omega import simulate, watchdog
    assert watchdog.main([]) == 1 and simulate.main([]) == 1
