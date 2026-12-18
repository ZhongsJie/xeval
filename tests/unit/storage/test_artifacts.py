"""Verify atomic persistence preserves existing documents on failure."""

from pathlib import Path

import pytest

from xeval.storage.artifacts import write_json


@pytest.mark.parametrize("failure", ["serialize", "replace"])
def test_failed_atomic_write_preserves_old_document_and_removes_temporary(
    tmp_path, monkeypatch, failure
):
    path = tmp_path / "result.json"
    path.write_text('{"original":true}\n')
    original = path.read_bytes()
    if failure == "replace":

        def broken(*args, **kwargs):
            """Fail the final replacement after the temporary file has been flushed."""
            raise OSError("replace unavailable")

        monkeypatch.setattr(Path, "replace", broken)
    with pytest.raises((TypeError, OSError)):
        write_json(path, {"new": object()} if failure == "serialize" else {"new": True})
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
