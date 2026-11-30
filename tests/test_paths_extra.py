"""Пути: ошибки записи, повреждённые данные и чистка манифеста."""

from __future__ import annotations

import codecs
import json
from pathlib import Path

import pytest

import core.paths as paths


def test_ensure_output_dir_write_probe_fails(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("нет прав")

    monkeypatch.setattr(paths.tempfile, "mkstemp", boom)
    with pytest.raises(PermissionError):
        paths.ensure_output_dir(tmp_path / "out")


def test_read_text_file_broken_utf16(tmp_path):
    path = tmp_path / "bad.txt"
    path.write_bytes(codecs.BOM_UTF16_LE + b"\x00")
    assert paths.read_text_file(path)


def test_write_text_file_atomic_removes_temp_on_error(tmp_path, monkeypatch):
    target = tmp_path / "out.txt"
    created = []
    real_mkstemp = paths.tempfile.mkstemp

    def tracked(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        created.append(name)
        return fd, name

    def boom(*args, **kwargs):
        raise OSError("нет записи")

    monkeypatch.setattr(paths.tempfile, "mkstemp", tracked)
    monkeypatch.setattr(paths.os, "replace", boom)
    with pytest.raises(OSError):
        paths.write_text_file_atomic(target, "текст")
    assert created
    assert not Path(created[0]).exists()
    assert not target.exists()


def test_backup_corrupt_file_error(tmp_path, monkeypatch):
    source = tmp_path / "settings.json"
    source.write_text("{}", encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("нет прав")

    monkeypatch.setattr(paths.os, "replace", boom)
    assert paths.backup_corrupt_file(source) is None


def test_load_manifest_variants(tmp_path):
    manifest = paths.manifest_path(tmp_path)
    manifest.write_text(json.dumps(["a.png"]), encoding="utf-8")
    assert paths.load_manifest(tmp_path) == ["a.png"]

    manifest.write_text(json.dumps(42), encoding="utf-8")
    assert paths.load_manifest(tmp_path) == []

    manifest.write_text(json.dumps({"files": "bad"}), encoding="utf-8")
    assert paths.load_manifest(tmp_path) == []


def test_cleanup_manifest_outside_and_missing(tmp_path):
    paths.write_json_atomic(
        paths.manifest_path(tmp_path),
        {"version": 1, "files": ["../evil.png", "missing.png"]},
    )
    removed, errors = paths.cleanup_manifest(tmp_path)
    assert removed == 0
    assert any("вне папки" in error for error in errors)


def test_cleanup_manifest_update_error(tmp_path, monkeypatch):
    target = tmp_path / "a.png"
    target.write_bytes(b"x")
    paths.write_json_atomic(
        paths.manifest_path(tmp_path), {"version": 1, "files": ["a.png"]}
    )
    real_unlink = Path.unlink

    def cannot_unlink(self, *args, **kwargs):
        if self.name == "a.png":
            raise OSError("не удалилось")
        return real_unlink(self, *args, **kwargs)

    def boom(*args, **kwargs):
        raise OSError("нет записи")

    monkeypatch.setattr(Path, "unlink", cannot_unlink)
    monkeypatch.setattr(paths, "save_manifest", boom)
    removed, errors = paths.cleanup_manifest(tmp_path)
    assert removed == 0
    assert any("манифест" in error for error in errors)
