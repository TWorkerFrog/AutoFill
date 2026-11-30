"""Фоновый генератор: успех, ошибка, отмена и прогресс."""

from __future__ import annotations

import logging
import threading

import pytest

import ui.worker as worker_module
from ui.worker import GenerationWorker


class FakeJob:
    """Минимальная заглушка GenerationJob: воркеру важен только сам объект."""


def test_run_emits_finished_with_result(qapp, monkeypatch):
    expected = object()
    calls: list[tuple] = []

    def fake_generate(job, on_progress, cancel_event):
        calls.append((job, on_progress, cancel_event))
        on_progress(1, 3, "Иванов")
        return expected

    monkeypatch.setattr(worker_module, "generate", fake_generate)

    job = FakeJob()
    worker = GenerationWorker(job)  # type: ignore[arg-type]
    finished: list[object] = []
    progress: list[tuple[int, int, str]] = []
    failed: list[str] = []
    worker.finished.connect(finished.append)
    worker.progress.connect(lambda done, total, name: progress.append((done, total, name)))
    worker.failed.connect(failed.append)

    worker.run()

    assert finished == [expected]
    assert progress == [(1, 3, "Иванов")]
    assert failed == []
    assert calls and calls[0][0] is job
    assert calls[0][2] is worker.cancel_event


def test_run_emits_failed_and_logs_traceback(qapp, monkeypatch, caplog):
    def boom(job, on_progress, cancel_event):
        raise RuntimeError("шаблон битый")

    monkeypatch.setattr(worker_module, "generate", boom)

    worker = GenerationWorker(FakeJob())  # type: ignore[arg-type]
    finished: list[object] = []
    failed: list[str] = []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)

    with caplog.at_level(logging.ERROR, logger="ui.worker"):
        worker.run()

    assert finished == []
    assert len(failed) == 1
    assert "RuntimeError" in failed[0]
    assert "шаблон битый" in failed[0]
    assert "Генерация завершилась ошибкой" in caplog.text


def test_cancel_sets_event(qapp):
    worker = GenerationWorker(FakeJob())  # type: ignore[arg-type]
    assert isinstance(worker.cancel_event, threading.Event)
    assert not worker.cancel_event.is_set()

    worker.cancel()

    assert worker.cancel_event.is_set()


def test_progress_slot_emits_signal(qapp):
    worker = GenerationWorker(FakeJob())  # type: ignore[arg-type]
    seen: list[tuple[int, int, str]] = []
    worker.progress.connect(lambda done, total, name: seen.append((done, total, name)))

    worker._on_progress(2, 5, "Петров")

    assert seen == [(2, 5, "Петров")]


@pytest.mark.parametrize("cancelled", [False, True])
def test_run_passes_cancel_state_to_generate(qapp, monkeypatch, cancelled):
    seen: dict[str, bool] = {}

    def fake_generate(job, on_progress, cancel_event):
        seen["cancel"] = cancel_event.is_set()
        return []

    monkeypatch.setattr(worker_module, "generate", fake_generate)
    worker = GenerationWorker(FakeJob())  # type: ignore[arg-type]
    if cancelled:
        worker.cancel()

    worker.run()

    assert seen["cancel"] is cancelled
