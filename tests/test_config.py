from omega import config


def test_repo_config_loads_with_contract_keys():
    c = config.load()
    for key in ("db_path", "check_interval_s", "fail_threshold", "grace_period_s", "boot_wait_s", "max_attempts",
                "memory_threshold_pct", "cost_per_second", "containers", "repair_order",
                "backup", "ai", "dashboard"):
        assert key in c
    assert c["containers"]["web"]["port"] == 8080
    assert c["containers"]["db"]["health_url"] is None
    assert c["repair_order"] == ["db", "web"]


def test_missing_keys_fall_back_to_defaults(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("cost_per_second: 1.5\nai: {model: x}\n", encoding="utf-8")
    c = config.load(p)
    assert c["cost_per_second"] == 1.5
    assert c["ai"]["model"] == "x"
    assert c["ai"]["timeout_s"] == 20          # nested default kept
    assert c["containers"]["db"]["port"] == 5432


def test_relative_paths_resolve_next_to_config(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("db_path: data/x.db\nbackup: {dir: bk}\n", encoding="utf-8")
    c = config.load(p)
    assert c["db_path"] == str((tmp_path / "data" / "x.db").resolve())
    assert c["backup"]["dir"] == str((tmp_path / "bk").resolve())


def test_env_var_picks_config(tmp_path, monkeypatch):
    p = tmp_path / "c.yaml"
    p.write_text("max_attempts: 9\n", encoding="utf-8")
    monkeypatch.setenv("OMEGA_CONFIG", str(p))
    assert config.load()["max_attempts"] == 9
