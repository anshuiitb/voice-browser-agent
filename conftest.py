import pytest

import lessons


@pytest.fixture(autouse=True)
def separate_notes(tmp_path, monkeypatch):
    """So tests never read or change what the agent has really learned."""
    monkeypatch.setattr(lessons, "FOLDER", tmp_path / "notes")
