import pytest

from gagely.contrail import GageResolutionError, resolve_gages, validate_gages

SITE_META = [
    {"location": "Station 2", "or_site_id": "200"},
    {"location": "City Hall", "or_site_id": "201"},
    {"location": "City Hall Annex", "or_site_id": "202"},
]


def test_resolve_gages_exact_match():
    outcome = resolve_gages(["Station 2"], SITE_META)
    assert outcome["resolved"] == {"Station 2": "200"}
    assert outcome["missing"] == []
    assert outcome["ambiguous"] == []


def test_resolve_gages_missing():
    outcome = resolve_gages(["Nonexistent Gage"], SITE_META)
    assert outcome["resolved"] == {}
    assert outcome["missing"] == ["Nonexistent Gage"]


def test_resolve_gages_ambiguous_token_match():
    # "Hall" is a token subset of both "City Hall" and "City Hall Annex".
    outcome = resolve_gages(["Hall"], SITE_META)
    assert outcome["resolved"] == {}
    assert len(outcome["ambiguous"]) == 1
    assert outcome["ambiguous"][0]["gage"] == "Hall"
    assert outcome["ambiguous"][0]["method"] == "tokens"


def test_validate_gages_returns_resolved_mapping():
    mapping = validate_gages(["Station 2", "City Hall Annex"], SITE_META)
    assert mapping == {"Station 2": "200", "City Hall Annex": "202"}


def test_validate_gages_raises_on_missing_or_ambiguous():
    with pytest.raises(GageResolutionError) as excinfo:
        validate_gages(["Station 2", "Nonexistent Gage", "Hall"], SITE_META)

    err = excinfo.value
    assert err.resolved == {"Station 2": "200"}
    assert err.missing == ["Nonexistent Gage"]
    assert [item["gage"] for item in err.ambiguous] == ["Hall"]
