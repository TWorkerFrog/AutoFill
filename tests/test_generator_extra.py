"""Генератор: ошибки сохранения, PDF-ветки и политики конфликтов."""

from __future__ import annotations

import builtins
import importlib.util
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

import core.generator as gen


@pytest.fixture
def template_file(tmp_path):
    path = tmp_path / "template.png"
    Image.new("RGB", (300, 200), "white").save(path, dpi=(150, 150))
    return path


@pytest.fixture
def config(any_ttf):
    return gen.RenderConfig(font_path=any_ttf, font_size=16)


def make_job(template_file, output_dir, config, **output):
    options = {"output_format": "png"}
    options.update(output)
    return gen.GenerationJob(
        template_path=str(template_file),
        people=(("Иванов", "Иван"), ("Петров", "Пётр")),
        render=config,
        output=gen.OutputConfig(str(output_dir), **options),
    )


def test_generation_result_total():
    result = gen.GenerationResult(output_dir="C:/out", created=2, skipped=1)
    assert result.total == 3
    result.errors.append(("name", "error"))
    assert result.total == 4


def test_parse_dpi_variants():
    assert gen._parse_dpi({}) == gen.DEFAULT_DPI
    assert gen._parse_dpi({"dpi": (300, 300)}) == 300.0
    assert gen._parse_dpi({"dpi": [200, 200]}) == 200.0
    assert gen._parse_dpi({"dpi": (5, 5)}) == gen.DEFAULT_DPI
    assert gen._parse_dpi({"dpi": ("x",)}) == gen.DEFAULT_DPI
    assert gen._parse_dpi({"dpi": "x"}) == gen.DEFAULT_DPI


def test_load_template_color_modes(tmp_path):
    for mode, color in (("P", 0), ("LA", (255, 0)), ("L", 128), ("RGBA", (1, 2, 3, 4))):
        path = tmp_path / f"{mode}.png"
        Image.new(mode, (20, 20), color).save(path)
        image, dpi = gen.load_template(path)
        assert image.mode in ("RGB", "RGBA")
        assert isinstance(dpi, float)


def test_load_font_errors(config):
    with pytest.raises(FileNotFoundError):
        gen.load_font(gen.RenderConfig(font_path="", font_size=10))
    with pytest.raises(ValueError):
        gen.load_font(gen.RenderConfig(font_path=config.font_path, font_size=0))
    with pytest.raises(FileNotFoundError):
        gen.load_font(gen.RenderConfig(font_path="C:/absent.ttf", font_size=10))


def test_lines_for_parts_auto(template_file, config, any_ttf):
    from PIL import ImageFont

    font = ImageFont.truetype(any_ttf, 16)
    auto = gen.RenderConfig(font_path=any_ttf, font_size=16, name_mode="auto", margin=2)
    lines = gen.lines_for_parts(["ОченьДлиннаяФамилия"], auto, font, 30)
    assert lines


def test_render_page_rgba_returns_rgba(template_file, config, any_ttf):
    from PIL import ImageFont

    rgba = Image.new("RGBA", (20, 20), (255, 255, 255, 255))
    cfg = gen.RenderConfig(font_path=any_ttf, font_size=8, text_color=(0, 0, 0, 100))
    image = gen.render_page(rgba, ["Тест"], ImageFont.truetype(any_ttf, 8), cfg)
    assert image.mode == "RGBA"


def test_flatten_to_rgb(template_file):
    image = Image.new("RGB", (10, 10), "white")
    assert gen._flatten_to_rgb(image) is not image
    rgba = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    assert gen._flatten_to_rgb(rgba).mode == "RGB"


def test_save_atomic_pdf_fallback_and_error(tmp_path, monkeypatch):
    from PIL import Image

    image = Image.new("RGB", (10, 10), "white")
    target = tmp_path / "out.pdf"
    real_save = Image.Image.save
    calls = []

    def flaky(self, *args, **kwargs):
        calls.append(kwargs)
        if kwargs.get("title"):
            raise TypeError("нет title")
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", flaky)
    gen._save_atomic(image, target, as_pdf=True, dpi=150.0, title="Test")
    assert target.is_file()
    assert any("title" in kwargs for kwargs in calls)

    target2 = tmp_path / "out2.png"
    monkeypatch.setattr(Image.Image, "save", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("диск")))
    with pytest.raises(OSError):
        gen._save_atomic(image, target2, as_pdf=False, dpi=150.0)
    assert not target2.exists()
    assert list(tmp_path.glob(".out2.png.*")) == []


def test_relative_files_skips_foreign(tmp_path):
    inside = tmp_path / "a.png"
    inside.write_bytes(b"x")
    assert gen._relative_files(tmp_path, [str(inside), str(tmp_path.parent / "foreign.png")]) == ["a.png"]
    assert gen._relative_files(tmp_path / "other", [str(inside)]) == []


def test_write_manifest_extends(tmp_path):
    from core.paths import save_manifest

    save_manifest(tmp_path, ["old.png"])
    gen._write_manifest(tmp_path, [str(tmp_path / "new.png")])
    from core.paths import load_manifest

    assert set(load_manifest(tmp_path)) == {"old.png", "new.png"}


def test_avoid_template_target_resolve_error(tmp_path, config, monkeypatch):
    from core.paths import PathAllocator

    target = tmp_path / "same.png"
    allocator = PathAllocator(tmp_path)
    used = set()

    def boom(self, *args, **kwargs):
        raise OSError("не резолвится")

    monkeypatch.setattr(Path, "resolve", boom)
    result = gen._avoid_template_target(target, target, allocator, "same", ".png", used)
    assert result == target


def test_safe_target_policies(tmp_path):
    from core.paths import PathAllocator

    allocator = PathAllocator(tmp_path)
    used = set()
    target, skip = gen._safe_target(None, tmp_path, "name", ".png", "number")
    assert target.name == "name.png"
    assert skip is False

    base = tmp_path / "name.png"
    base.write_bytes(b"x")
    assert gen._safe_target(allocator, tmp_path, "name", ".png", "cancel") == (base, True)
    assert gen._safe_target(PathAllocator(tmp_path), tmp_path, "name", ".png", "skip") == (base, True)

    used = {"dup.png"}
    for policy in ("cancel", "replace", "skip"):
        target, skip = gen._safe_target(
            PathAllocator(tmp_path), tmp_path, "dup", ".png", policy, used,
        )
        assert skip is False
        assert target.name.startswith("dup")

    used = set()
    target, skip = gen._safe_target(
        PathAllocator(tmp_path), tmp_path, "new", ".png", "cancel", used,
    )
    assert skip is False and "new.png" in used
    target, skip = gen._safe_target(
        PathAllocator(tmp_path), tmp_path, "new", ".png", "replace", used,
    )
    assert skip is False
    used = set()
    target, skip = gen._safe_target(
        PathAllocator(tmp_path), tmp_path, "new", ".png", "skip", used,
    )
    assert skip is False and "new.png" in used


def test_try_merge_pdfs_import_and_failure(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "pypdf", None)
    assert gen._try_merge_pdfs([], tmp_path / "out.pdf", "title") is False
    monkeypatch.delitem(sys.modules, "pypdf", raising=False)

    assert gen._try_merge_pdfs([tmp_path / "absent.pdf"], tmp_path / "out.pdf", "") is False


def test_single_pdf_cancel_and_page_error(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out"
    job = make_job(template_file, output, config, output_format="pdf", pdf_mode="single")

    cancel = threading.Event()
    cancel.set()
    result = gen.generate(job, cancel_event=cancel)
    assert result.cancelled is True
    assert result.created == 0

    cancel.clear()
    from core import generator as module

    real_render = module.render_page

    def flaky(template, parts, font, render_config):
        if parts[0] == "Петров":
            raise RuntimeError("сбой страницы")
        return real_render(template, parts, font, render_config)

    monkeypatch.setattr(module, "render_page", flaky)
    result = gen.generate(job)
    assert result.created == 1
    assert len(result.errors) == 1
    assert result.files


def test_single_pdf_no_pypdf_branches(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out-fallback"
    job = make_job(
        template_file, output, config,
        output_format="pdf", pdf_mode="single", pdf_name="Fallback",
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    result = gen.generate(job)
    assert result.created == 2
    assert len(result.files) == 1

    output2 = tmp_path / "out-fallback-error"
    job2 = make_job(
        template_file, output2, config,
        output_format="pdf", pdf_mode="single", pdf_name="Bad",
    )
    from PIL import Image

    real_save = Image.Image.save
    monkeypatch.setattr(
        Image.Image, "save",
        lambda self, *args, **kwargs: real_save(self, *args, **kwargs) if args[1] != "PDF" else (_ for _ in ()).throw(RuntimeError("письмо не пошло")),
    )
    with pytest.raises(RuntimeError):
        gen.generate(job2)


def test_single_pdf_title_fallback(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out-title"
    job = make_job(
        template_file, output, config,
        output_format="pdf", pdf_mode="single", pdf_name="Title",
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    from PIL import Image

    real_save = Image.Image.save

    def flaky(self, *args, **kwargs):
        if kwargs.get("title"):
            raise TypeError("нет метаданных")
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", flaky)
    result = gen.generate(job)
    assert result.files


def test_generate_cleanup_logs_errors(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out"
    job = make_job(template_file, output, config, cleanup_previous=True)
    monkeypatch.setattr(gen, "cleanup_manifest", lambda *args, **kwargs: (0, ["не удалилось"]))
    result = gen.generate(job)
    assert result.created == 2


def test_generate_single_pdf_cancel_and_skip(template_file, tmp_path, config):
    output = tmp_path / "out"
    target = output / "All.pdf"
    output.mkdir()
    target.write_bytes(b"old")

    for policy, expected in (("cancel", "cancelled"), ("skip", "skipped")):
        job = make_job(
            template_file, output, config,
            output_format="pdf", pdf_mode="single", pdf_name="All", conflict_policy=policy,
        )
        result = gen.generate(job)
        assert getattr(result, expected) is True or getattr(result, expected) == 2
        assert result.created == 0


def test_generate_multi_cancel_policy_existing(template_file, tmp_path, config):
    output = tmp_path / "out"
    output.mkdir()
    (output / "Иванов_Иван.png").write_bytes(b"old")
    job = make_job(template_file, output, config, conflict_policy="cancel")
    result = gen.generate(job)
    assert result.cancelled is True
    assert result.created == 0


def test_generate_multi_error_collected(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out"
    job = make_job(template_file, output, config)
    monkeypatch.setattr(
        gen, "render_page",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("сбой")),
    )
    result = gen.generate(job)
    assert result.created == 0
    assert len(result.errors) == 2


def test_generate_avoid_template_error(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out"
    job = make_job(template_file, output, config)
    monkeypatch.setattr(gen, "_avoid_template_target", lambda *args: (_ for _ in ()).throw(RuntimeError("ошибка имени")))
    result = gen.generate(job)
    assert result.created == 0
    assert len(result.errors) == 2


def test_safe_target_cancel_duplicate_without_existing(tmp_path):
    from core.paths import PathAllocator

    used = {"free.png"}
    target, skip = gen._safe_target(
        PathAllocator(tmp_path), tmp_path, "free", ".png", "cancel", used,
    )
    assert skip is False
    assert target.name.startswith("free")


def test_single_pdf_progress_and_merge_failure(template_file, tmp_path, config, monkeypatch):
    output = tmp_path / "out"
    job = make_job(
        template_file, output, config,
        output_format="pdf", pdf_mode="single", pdf_name="Progress",
    )
    calls = []
    monkeypatch.setattr(gen, "_try_merge_pdfs", lambda *args: True)
    result = gen.generate(job, progress=lambda done, total, name: calls.append(done))
    assert result.files
    assert calls[0] == 0 and calls[-1] == 2

    output2 = tmp_path / "out-merge"
    job2 = make_job(
        template_file, output2, config,
        output_format="pdf", pdf_mode="single", pdf_name="Fail",
    )
    monkeypatch.setattr(gen, "_try_merge_pdfs", lambda *args: False)
    with pytest.raises(RuntimeError, match="объединить"):
        gen.generate(job2)


def test_builtins_import_is_not_patched():
    assert callable(builtins.open)
