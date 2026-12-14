import pytest

from mm import config


def test_loads_real_config(root):
    cfg = config.load(root)
    assert cfg.scoring["model_version"].startswith("v")
    assert cfg.path("db") == root / "data" / "mm.db"
    assert cfg.get("cost.monthly_ceiling_usd") > 0
    assert cfg.get("nope.nothing", 5) == 5


def test_missing_key_names_file_and_key(root):
    p = root / "config" / "settings.yaml"
    p.write_text(p.read_text().replace("monthly_ceiling_usd: 50", "other: 1"))
    with pytest.raises(config.ConfigError, match="settings.yaml.*cost.monthly_ceiling_usd"):
        config.load(root)


def test_wrong_type(root):
    p = root / "config" / "settings.yaml"
    p.write_text(p.read_text().replace("max_age_days: 7 ", "max_age_days: soon "))
    with pytest.raises(config.ConfigError, match="backup.max_age_days"):
        config.load(root)


def test_bool_is_not_int(root):
    p = root / "config" / "settings.yaml"
    p.write_text(p.read_text().replace("keep: 30", "keep: true"))
    with pytest.raises(config.ConfigError, match="backup.keep"):
        config.load(root)


def test_invalid_yaml(root):
    (root / "config" / "scoring.yaml").write_text("a: [unclosed")
    with pytest.raises(config.ConfigError, match="invalid YAML"):
        config.load(root)


def test_non_mapping_yaml(root):
    (root / "config" / "scoring.yaml").write_text("- just\n- a list\n")
    with pytest.raises(config.ConfigError, match="mapping"):
        config.load(root)


def test_missing_file(root):
    (root / "config" / "scoring.yaml").unlink()
    with pytest.raises(config.ConfigError, match="missing config file"):
        config.load(root)


def test_dotenv_and_env_precedence(root, monkeypatch):
    (root / ".env").write_text('# c\nETSY_API_KEY="abc"\nEMPTY=\nnoequals\nB=\'x\'\n')
    cfg = config.load(root)
    assert cfg.secret("ETSY_API_KEY") == "abc"
    assert cfg.secret("EMPTY") is None
    assert cfg.secret_names_present == ["B", "ETSY_API_KEY"]
    monkeypatch.setenv("ETSY_API_KEY", "fromenv")
    assert cfg.secret("ETSY_API_KEY") == "fromenv"
    assert "abc" not in repr(cfg)


def test_find_root(root):
    sub = root / "a" / "b"
    sub.mkdir(parents=True)
    assert config.find_root(sub) == root.resolve()
    with pytest.raises(config.ConfigError):
        config.find_root(root.parent)
