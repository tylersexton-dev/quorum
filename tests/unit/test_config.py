from pathlib import Path

import pytest

from quorum.config import (
    ConfigError,
    Settings,
    load_chunk_settings,
    load_model_settings,
    load_settings,
)


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("QUORUM_DATABASE_URL", raising=False)


def test_settings_read_the_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", "postgresql://u:secret@h/db")
    monkeypatch.setenv("QUORUM_TOP_N", "5")

    settings = load_settings()

    assert settings.database_url.get_secret_value() == "postgresql://u:secret@h/db"
    assert (settings.top_n, settings.chunk_tokens) == (5, 512)


def test_database_url_never_appears_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", "postgresql://u:secret@h/db")

    assert "secret" not in repr(load_settings())


def test_missing_database_url_names_the_variable() -> None:
    with pytest.raises(ConfigError, match="QUORUM_DATABASE_URL"):
        load_settings()


def test_empty_database_url_counts_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", "")

    with pytest.raises(ConfigError, match="QUORUM_DATABASE_URL"):
        load_settings()


def test_a_non_numeric_count_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", "postgresql://h/db")
    monkeypatch.setenv("QUORUM_TOP_N", "many")

    with pytest.raises(ConfigError, match="QUORUM_TOP_N"):
        load_settings()


def test_env_file_supplies_values_and_ignores_unrelated_keys(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("QUORUM_DATABASE_URL=postgresql://h/db\nPOSTGRES_PASSWORD=x\n")

    assert load_settings().database_url.get_secret_value() == "postgresql://h/db"


def test_an_overlap_that_does_not_fit_in_a_chunk_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QUORUM_DATABASE_URL", "postgresql://h/db")
    monkeypatch.setenv("QUORUM_CHUNK_TOKENS", "100")
    monkeypatch.setenv("QUORUM_CHUNK_OVERLAP", "100")

    with pytest.raises(ConfigError, match="QUORUM_CHUNK_OVERLAP"):
        load_settings()


def test_model_settings_need_no_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_MODEL_DIR", "/srv/models")

    assert load_model_settings().model_dir == Path("/srv/models")


def test_chunk_settings_need_no_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUORUM_CHUNK_TOKENS", "256")

    settings = load_chunk_settings()

    assert (settings.chunk_tokens, settings.chunk_overlap) == (256, 64)


def test_every_setting_has_an_empty_entry_in_env_example() -> None:
    example = (Path(__file__).parents[2] / ".env.example").read_text().splitlines()
    declared = {line.removesuffix("=") for line in example if line.endswith("=")}

    assert {f"QUORUM_{name.upper()}" for name in Settings.model_fields} <= declared
