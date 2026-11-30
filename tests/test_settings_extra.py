"""Настройки: запасной каталог и ошибки сохранения."""

from __future__ import annotations

from pathlib import Path

import pytest

import core.settings as settings


def test_app_data_dir_fallback(monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    assert settings.app_data_dir() == Path.home() / ".autofill"


def test_normalize_settings_non_dict():
    result = settings.normalize_settings("не словарь")
    assert isinstance(result, settings.AppSettings)


def test_settings_save_error(tmp_path, monkeypatch):
    store = settings.SettingsStore(tmp_path / "settings.json")

    def boom(*args, **kwargs):
        raise OSError("нет записи")

    monkeypatch.setattr(settings, "write_json_atomic", boom)
    with pytest.raises(OSError):
        store.save(settings.AppSettings())
