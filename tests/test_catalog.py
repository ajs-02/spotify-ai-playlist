import pytest
from pydantic import ValidationError
from playlist.contracts import Catalog
from playlist.fixtures import fixture_catalog


@pytest.mark.parametrize("corruption", ["release", "duplicate", "bpm", "key", "cutoff", "uncovered"])
def test_catalog_rejects_ineligible_fixture_data(corruption):
    data = fixture_catalog().model_dump(mode="json")
    if corruption == "release":
        data["evidence"][0]["release_id"] = "00000000-0000-4000-8000-999999999999"
    elif corruption == "duplicate":
        data["recordings"].append(data["recordings"][0])
    elif corruption == "bpm":
        data["recordings"][0]["bpm"] = 0
    elif corruption == "key":
        data["recordings"][0]["key"] = "unknown"
    elif corruption == "cutoff":
        data["evidence"][0]["review_year"] = 2023
    else:
        data["evidence"][0]["recording_ids"].pop()
    with pytest.raises(ValidationError):
        Catalog.model_validate(data)
