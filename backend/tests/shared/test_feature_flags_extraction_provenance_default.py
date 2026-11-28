"""Structured extraction, field-set authoring and source provenance are default
on with a kill switch (CLAUDE.md "Feature flags")."""

import pytest

from apis.shared.feature_flags import (
    document_extract_enabled,
    field_set_authoring_enabled,
    source_provenance_enabled,
)


@pytest.mark.parametrize("variable,reader", [
    ("DOCUMENT_EXTRACT_ENABLED", document_extract_enabled),
    ("FIELD_SET_AUTHORING_ENABLED", field_set_authoring_enabled),
    ("SOURCE_PROVENANCE_ENABLED", source_provenance_enabled),
])
@pytest.mark.parametrize(
    "value,expected",
    [(None, True), ("", True), ("true", True), ("yes", True), ("false", False), (" FALSE ", False)],
)
def test_off_only_when_explicitly_disabled(monkeypatch, variable, reader, value, expected):
    if value is None:
        monkeypatch.delenv(variable, raising=False)
    else:
        monkeypatch.setenv(variable, value)
    assert reader() is expected
