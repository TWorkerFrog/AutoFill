"""Метаданные шрифтов, порядок начертаний и кеш сканирования."""

from __future__ import annotations

import pytest

from core.font_utils import (
    STYLE_ORDER,
    get_font_metadata,
    ordered_style_names,
)


@pytest.fixture(scope="module")
def arial_ttf(any_ttf):
    return any_ttf


class TestGetFontMetadata:
    def test_real_font_has_family(self, arial_ttf):
        family, style = get_font_metadata(arial_ttf)
        assert family is not None and family.strip()
        assert style is not None and style.strip()

    def test_garbage_file_returns_none_pair(self, tmp_path):
        fake = tmp_path / "fake.ttf"
        fake.write_bytes(b"not a font at all" * 10)
        assert get_font_metadata(fake) == (None, None)

    def test_empty_file_returns_none_pair(self, tmp_path):
        fake = tmp_path / "empty.ttf"
        fake.write_bytes(b"")
        assert get_font_metadata(fake) == (None, None)

    def test_missing_file_returns_none_pair(self, tmp_path):
        assert get_font_metadata(tmp_path / "absent.ttf") == (None, None)


class TestOrderedStyleNames:
    def test_regular_before_bold_before_italic(self):
        ordered = ordered_style_names(["Bold", "Italic", "Regular"])
        assert ordered == ["Regular", "Bold", "Italic"]

    def test_weights_from_thin_to_black(self):
        ordered = ordered_style_names(["Black", "Thin", "Medium", "Light", "Bold"])
        assert ordered == ["Thin", "Light", "Medium", "Bold", "Black"]

    def test_italic_variants_grouped_after_uprights(self):
        ordered = ordered_style_names(["Bold Italic", "Bold", "Thin"])
        assert ordered.index("Bold Italic") > ordered.index("Bold")
        assert ordered[0] == "Thin"

    def test_unknown_styles_go_last_alphabetically(self):
        ordered = ordered_style_names(["Zeta", "Regular", "Alpha Custom"])
        assert ordered[-2:] == ["Alpha Custom", "Zeta"]
        assert ordered[0] == "Regular"

    def test_empty_input(self):
        assert ordered_style_names([]) == []

    def test_style_order_has_no_duplicates(self):
        assert len(STYLE_ORDER) == len(set(STYLE_ORDER))


class FakeNameRecord:
    def __init__(self, name_id, value, platform_id=3, lang_id=0x409, broken=False):
        self.nameID = name_id
        self._value = value
        self.platformID = platform_id
        self.langID = lang_id
        self._broken = broken

    def toUnicode(self):
        if self._broken:
            raise ValueError("битая запись")
        return self._value


class FakeFont:
    def __init__(self, records=None):
        self.names = records or []
        self.closed = False

    def __getitem__(self, key):
        if key != "name":
            raise KeyError(key)
        return self

    def close(self):
        self.closed = True


class FakeCollection:
    def __init__(self, fonts):
        self.fonts = fonts
        self.closed = False

    def close(self):
        self.closed = True


class TestNameRecordValue:
    def test_missing_name_table(self, monkeypatch):
        import core.font_utils as fu

        class EmptyFont:
            def __getitem__(self, key):
                raise KeyError(key)

        assert fu._name_record_value(EmptyFont(), 16) is None

    def test_no_records_for_id(self):
        import core.font_utils as fu

        font = FakeFont([FakeNameRecord(1, "Другое")])
        assert fu._name_record_value(font, 16) is None

    def test_prefers_english_windows_record(self):
        import core.font_utils as fu

        records = [
            FakeNameRecord(16, "  Другой  ", platform_id=1, lang_id=7),
            FakeNameRecord(16, "  Arial  ", platform_id=3, lang_id=0x409),
        ]
        assert fu._name_record_value(FakeFont(records), 16) == "Arial"

    def test_skips_broken_records(self):
        import core.font_utils as fu

        records = [
            FakeNameRecord(16, "", platform_id=3, lang_id=0x409),
            FakeNameRecord(16, "x", broken=True),
            FakeNameRecord(16, "  Рабочий  ", platform_id=1, lang_id=7),
        ]
        assert fu._name_record_value(FakeFont(records), 16) == "Рабочий"

    def test_all_records_broken(self):
        import core.font_utils as fu

        records = [FakeNameRecord(16, "x", broken=True)]
        assert fu._name_record_value(FakeFont(records), 16) is None


class TestGetFontMetadataExtra:
    def test_single_font_uses_typographic_names(self, monkeypatch):
        import core.font_utils as fu

        font = FakeFont([
            FakeNameRecord(16, "Typo Family"), FakeNameRecord(1, "Legacy"),
            FakeNameRecord(17, "Bold"), FakeNameRecord(2, "Regular"),
        ])
        monkeypatch.setattr(fu, "TTFont", lambda *a, **k: font)
        assert fu.get_font_metadata("C:/font.ttf") == ("Typo Family", "Bold")
        assert font.closed is True

    def test_falls_back_to_legacy_names_and_regular(self, monkeypatch):
        import core.font_utils as fu

        font = FakeFont([FakeNameRecord(1, "Legacy Family")])
        monkeypatch.setattr(fu, "TTFont", lambda *a, **k: font)
        assert fu.get_font_metadata("C:/font.otf") == ("Legacy Family", "Regular")

    def test_collection_uses_first_font(self, monkeypatch):
        import core.font_utils as fu

        font = FakeFont([FakeNameRecord(16, "Collection Font")])
        collection = FakeCollection([font])
        monkeypatch.setattr(fu, "TTCollection", lambda *a, **k: collection)
        assert fu.get_font_metadata("C:/font.ttc") == ("Collection Font", "Regular")
        assert font.closed is True
        assert collection.closed is True

    def test_empty_collection(self, monkeypatch):
        import core.font_utils as fu

        collection = FakeCollection([])
        monkeypatch.setattr(fu, "TTCollection", lambda *a, **k: collection)
        assert fu.get_font_metadata("C:/font.ttc") == (None, None)
        assert collection.closed is True

    def test_close_errors_are_ignored(self, monkeypatch):
        import core.font_utils as fu

        class BadFont(FakeFont):
            def close(self):
                raise OSError("не закрылось")

        font = BadFont([FakeNameRecord(16, "Family")])
        monkeypatch.setattr(fu, "TTFont", lambda *a, **k: font)
        assert fu.get_font_metadata("C:/font.ttf") == ("Family", "Regular")


class TestFontRootsAndCache:
    def test_cache_path_uses_localappdata_or_home(self, monkeypatch, tmp_path):
        import core.font_utils as fu

        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.delenv("APPDATA", raising=False)
        assert fu._cache_path() == tmp_path / "AutoFill" / "fonts_cache.json"

        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
        assert fu._cache_path() == tmp_path / "roaming" / "AutoFill" / "fonts_cache.json"

        monkeypatch.delenv("APPDATA", raising=False)
        monkeypatch.setattr(fu.Path, "home", staticmethod(lambda: tmp_path))
        assert fu._cache_path() == tmp_path / ".autofill" / "fonts_cache.json"

    def test_windows_roots(self, monkeypatch, tmp_path):
        import core.font_utils as fu

        monkeypatch.setattr(fu.os, "name", "nt")
        monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
        roots = fu._font_roots()
        assert roots[0] == tmp_path / "Windows" / "Fonts"
        assert roots[1] == tmp_path / "Local" / "Microsoft" / "Windows" / "Fonts"

    def test_non_windows_roots(self, monkeypatch, tmp_path):
        import core.font_utils as fu

        monkeypatch.setattr(fu.os, "name", "posix")
        monkeypatch.setattr(fu.Path, "home", staticmethod(lambda: tmp_path))
        roots = fu._font_roots()
        assert roots[0] == fu.Path("/usr/share/fonts")
        assert roots[2] == tmp_path / ".local" / "share" / "fonts"
        assert roots[3] == tmp_path / "Library" / "Fonts"

    def test_root_signature_missing_root(self, tmp_path):
        import core.font_utils as fu

        signature = fu._roots_signature([tmp_path / "absent"])
        assert signature[str(tmp_path / "absent")] == [0, 0]

    def test_load_cache_missing_and_broken(self, tmp_path, monkeypatch):
        import core.font_utils as fu

        monkeypatch.setattr(fu, "_cache_path", lambda: tmp_path / "no.json")
        assert fu._load_cache([]) is None

        bad = tmp_path / "bad.json"
        bad.write_text("{ошибка", encoding="utf-8")
        monkeypatch.setattr(fu, "_cache_path", lambda: bad)
        assert fu._load_cache([]) is None

    def test_load_cache_rejects_wrong_version_roots_and_shape(self, tmp_path, monkeypatch):
        import json

        import core.font_utils as fu

        root = tmp_path / "fonts"
        root.mkdir()
        signature = fu._roots_signature([root])
        path = tmp_path / "cache.json"
        monkeypatch.setattr(fu, "_cache_path", lambda: path)

        path.write_text(json.dumps({"version": 1, "roots": signature, "fonts": []}), encoding="utf-8")
        assert fu._load_cache([root]) is None

        path.write_text(json.dumps({"version": fu._CACHE_VERSION, "roots": {}, "fonts": []}), encoding="utf-8")
        assert fu._load_cache([root]) is None

        path.write_text(
            json.dumps({"version": fu._CACHE_VERSION, "roots": signature, "fonts": "not-a-list"}),
            encoding="utf-8",
        )
        assert fu._load_cache([root]) is None
        for fonts in ([["a", "b"]], [["a", "b", 3]], [None]):
            path.write_text(
                json.dumps({"version": fu._CACHE_VERSION, "roots": signature, "fonts": fonts}),
                encoding="utf-8",
            )
            assert fu._load_cache([root]) == []

    def test_load_cache_valid(self, tmp_path, monkeypatch):
        import json

        import core.font_utils as fu

        root = tmp_path / "fonts"
        root.mkdir()
        signature = fu._roots_signature([root])
        path = tmp_path / "cache.json"
        path.write_text(
            json.dumps({
                "version": fu._CACHE_VERSION,
                "roots": signature,
                "fonts": [["C:/a.ttf", "Arial", "Regular"]],
            }),
            encoding="utf-8",
        )
        monkeypatch.setattr(fu, "_cache_path", lambda: path)
        assert fu._load_cache([root]) == [["C:/a.ttf", "Arial", "Regular"]]

    def test_save_cache_writes_and_ignores_errors(self, tmp_path, monkeypatch):
        import json

        import core.font_utils as fu

        path = tmp_path / "cache.json"
        monkeypatch.setattr(fu, "_cache_path", lambda: path)
        fu._save_cache([tmp_path], [["C:/a.ttf", "Arial", "Regular"]])
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["version"] == fu._CACHE_VERSION
        assert data["fonts"] == [["C:/a.ttf", "Arial", "Regular"]]
        assert "created" in data

        monkeypatch.setattr(fu, "write_json_atomic", lambda *a, **k: (_ for _ in ()).throw(OSError("нет")))
        fu._save_cache([], [])


class TestBuildFonts:
    def test_build_fonts_defaults_and_sort(self):
        import core.font_utils as fu

        fonts = fu._build_fonts([
            ("C:/b.ttf", "  Beta  ", ""),
            ("C:/a.ttf", "", "Bold"),
            ("C:/a2.ttf", "Alpha", "Regular"),
            ("C:/a3.ttf", "Alpha", "Regular"),
        ])
        assert list(fonts) == ["a", "Alpha", "Beta"]
        assert fonts["a"]["Bold"] == "C:/a.ttf"
        assert fonts["Alpha"]["Regular"] == "C:/a2.ttf"
        assert fonts["Beta"]["Regular"] == "C:/b.ttf"

    def test_merge_style_suffix_families(self):
        import core.font_utils as fu

        fonts = {
            "Montserrat": {"Regular": "r.ttf", "Italic": "i.ttf"},
            "Montserrat Black": {"Regular": "b.ttf", "Italic": "bi.ttf", "Bold": "bb.ttf"},
            "Arial Narrow": {"Regular": "n.ttf"},
            "Orphan Bold": {"Regular": "o.ttf"},
        }
        fu._merge_style_suffix_families(fonts)
        assert fonts["Montserrat"]["Black"] == "b.ttf"
        assert fonts["Montserrat"]["Black Italic"] == "bi.ttf"
        assert fonts["Montserrat"]["Black Bold"] == "bb.ttf"
        assert "Montserrat Black" not in fonts
        assert "Arial Narrow" in fonts
        assert "Orphan Bold" in fonts


class TestScanFonts:
    def test_scan_fonts_builds_from_roots(self, tmp_path, monkeypatch):
        import core.font_utils as fu

        root = tmp_path / "fonts"
        root.mkdir()
        (root / "a.ttf").write_bytes(b"a")
        (root / "b.otf").write_bytes(b"b")
        (root / "c.TTC").write_bytes(b"c")
        (root / "readme.txt").write_text("ignore", encoding="utf-8")

        monkeypatch.setattr(fu, "_font_roots", lambda: [root])
        monkeypatch.setattr(fu, "_load_cache", lambda roots: None)
        saved = []
        monkeypatch.setattr(fu, "_save_cache", lambda roots, entries: saved.append(entries))
        monkeypatch.setattr(
            fu, "get_font_metadata",
            lambda path: ("Family" if path.endswith(("a.ttf", "c.TTC")) else "Other", "Regular"),
        )
        fonts = fu.scan_fonts(use_cache=True)
        assert fonts["Family"]["Regular"].endswith("a.ttf")
        assert fonts["Other"]["Regular"].endswith("b.otf")
        assert len(saved[0]) == 3

    def test_scan_fonts_uses_cache(self, tmp_path, monkeypatch):
        import core.font_utils as fu

        root = tmp_path / "fonts"
        root.mkdir()
        monkeypatch.setattr(fu, "_font_roots", lambda: [root])
        monkeypatch.setattr(fu, "_load_cache", lambda roots: [["C:/cached.ttf", "Cached", "Regular"]])

        def fail(*args, **kwargs):
            pytest.fail("не должно сканироваться")

        monkeypatch.setattr(fu.os, "walk", fail)
        assert fu.scan_fonts() == {"Cached": {"Regular": "C:/cached.ttf"}}

    def test_scan_fonts_deduplicates_and_no_cache(self, tmp_path, monkeypatch):
        import core.font_utils as fu

        root = tmp_path / "fonts"
        root.mkdir()
        (root / "dup.ttf").write_bytes(b"x")

        monkeypatch.setattr(fu, "_font_roots", lambda: [root])
        monkeypatch.setattr(fu, "_load_cache", lambda roots: None)
        monkeypatch.setattr(
            fu.os, "walk",
            lambda path: [(str(root), [], ["dup.ttf", "dup.ttf", "readme.txt"])],
        )
        monkeypatch.setattr(fu, "get_font_metadata", lambda path: ("Dup", "Regular"))
        fonts = fu.scan_fonts(use_cache=False)
        assert list(fonts) == ["Dup"]
        assert len(fonts["Dup"]) == 1


class TestResolveFontPath:
    def test_exact_case_insensitive(self, tmp_path):
        import core.font_utils as fu

        path = tmp_path / "font.ttf"
        path.write_bytes(b"x")
        fonts = {"Arial": {"Regular": str(path), "Bold": str(path)}}
        assert fu.resolve_font_path(fonts, "  arial  ", "bold") == str(path)

    def test_falls_back_to_regular_then_first(self, tmp_path):
        import core.font_utils as fu

        path1 = tmp_path / "1.ttf"
        path2 = tmp_path / "2.ttf"
        path1.write_bytes(b"x")
        path2.write_bytes(b"y")
        fonts = {"F": {"Oblique": str(path1)}}
        assert fu.resolve_font_path(fonts, "F", "Missing") == str(path1)
        fonts = {"F": {"Regular": str(path2), "Oblique": str(path1)}}
        assert fu.resolve_font_path(fonts, "F", "Missing") == str(path2)

    def test_missing_family_empty_family_and_missing_file(self, tmp_path):
        import core.font_utils as fu

        assert fu.resolve_font_path({}, "") is None
        assert fu.resolve_font_path({"Arial": {"Regular": "C:/x.ttf"}}, "Missing") is None
        assert fu.resolve_font_path({"Arial": {}}, "Arial") is None
        assert fu.resolve_font_path({"Arial": {"Regular": str(tmp_path / "no.ttf")}}, "Arial") is None

