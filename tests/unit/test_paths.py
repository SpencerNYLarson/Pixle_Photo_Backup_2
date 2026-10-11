from pathlib import Path

import pixle_backup.paths as paths


def test_app_root_is_repo_root_in_dev() -> None:
    assert paths.app_root() == Path(paths.__file__).resolve().parents[2]


def test_env_overrides(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PIXLE_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("PIXLE_STATE_DIR", str(tmp_path / "st"))
    monkeypatch.setenv("PIXLE_LOG_DIR", str(tmp_path / "lg"))
    assert paths.config_dir() == tmp_path / "cfg"
    assert paths.state_dir() == tmp_path / "st"
    assert paths.log_dir() == tmp_path / "lg"


def test_default_dirs_under_app_root(monkeypatch) -> None:
    monkeypatch.delenv("PIXLE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("PIXLE_STATE_DIR", raising=False)
    monkeypatch.delenv("PIXLE_LOG_DIR", raising=False)
    root = paths.app_root()
    assert paths.config_dir() == root / "config"
    assert paths.state_dir() == root / "state"
    assert paths.log_dir() == root / "logs"
