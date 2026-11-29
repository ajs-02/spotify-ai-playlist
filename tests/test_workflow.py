import os
from pathlib import Path

from playlist.workflow import run_fixture


def test_fixture_preview_round_trips_through_postgres(tmp_path: Path):
    dsn = os.environ["TEST_DATABASE_URL"]
    first = run_fixture(dsn, tmp_path)
    second = run_fixture(dsn, tmp_path)
    assert first.preview == second.preview
    assert first.preview.duration_seconds == 1800
    assert first.preview.duration_status == "within_target"
    assert len(first.preview.recording_ids) == 6
    assert len(set(first.preview.recording_ids)) == 6
    assert first.catalog_version == second.catalog_version
    assert len(list(tmp_path.glob("*.json"))) == 2
    assert "password" not in first.model_dump_json()
import json
import subprocess
import sys
import pytest
from pydantic import ValidationError
from playlist.contracts import Run
from playlist.fixtures import fixture_catalog
from playlist.workflow import load_catalog


def test_catalog_version_cannot_be_reused_for_changed_data():
    dsn = os.environ["TEST_DATABASE_URL"]
    original = fixture_catalog()
    load_catalog(dsn, original)
    changed = original.model_dump()
    changed["recordings"][0]["title"] = "Different version"
    with pytest.raises(ValueError, match="different data"):
        load_catalog(dsn, type(original).model_validate(changed))
    assert load_catalog(dsn, original) == original


@pytest.mark.parametrize("corruption", ["recording", "evidence", "duration", "schema", "duplicate"])
def test_artifact_rejects_corrupt_trace(tmp_path, corruption):
    run = run_fixture(os.environ["TEST_DATABASE_URL"], tmp_path)
    data = json.loads(run.model_dump_json())
    if corruption == "recording":
        data["rankings"][0]["recording_id"] = "00000000-0000-4000-8000-999999999999"
    elif corruption == "evidence":
        data["candidates"][0]["evidence_ids"] = ["invented"]
    elif corruption == "duration":
        data["preview"]["duration_seconds"] = 1
    elif corruption == "schema":
        data["schema_version"] = 2
    else:
        data["preview"]["recording_ids"].append(data["preview"]["recording_ids"][0])
    with pytest.raises(ValidationError):
        Run.model_validate(data)


def test_cli_writes_readable_artifact_and_omits_environment_secrets(tmp_path):
    env = dict(os.environ, DATABASE_URL=os.environ["TEST_DATABASE_URL"],
               SPOTIFY_CLIENT_SECRET="must-not-appear-in-output")
    result = subprocess.run([sys.executable, "-m", "playlist.cli", "fixture-preview",
                             "--output", str(tmp_path)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    artifact = next(tmp_path.glob("*.json"))
    assert Run.model_validate_json(artifact.read_text()).preview.duration_seconds == 1800
    assert "must-not-appear-in-output" not in artifact.read_text() + result.stdout + result.stderr


def test_cli_database_error_does_not_disclose_credentials(tmp_path):
    env = dict(os.environ, DATABASE_URL="postgresql://user:secret-sentinel@127.0.0.1:1/db?connect_timeout=1")
    result = subprocess.run([sys.executable, "-m", "playlist.cli", "fixture-preview",
                             "--output", str(tmp_path)], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert "secret-sentinel" not in result.stdout + result.stderr
    assert not list(tmp_path.glob("*.json"))
