"""Локализация: словарь EN полон, tr() и язык работают согласованно.

Главный тест — скан всех ``tr("...")`` литералов в исходниках: каждая
русская строка интерфейса обязана иметь английский перевод.  Забытая
строка в ``i18n_en.py`` роняет тест, а не уезжает пользователю.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    is_english,
    language,
    set_language,
    tr,
)
from core.i18n_en import EN

ROOT = Path(__file__).resolve().parents[1]


def _iter_sources():
    for folder in ("core", "ui"):
        yield from (ROOT / folder).rglob("*.py")
    yield ROOT / "main.py"


# Ключи словаря, которых больше нет в исходниках: остались от прошлой схемы,
# где tr() вызывали на кусках склеенных строк.  Список зафиксирован явно,
# чтобы новые мёртвые ключи ловились тестом.  Чистится отдельной задачей.
KNOWN_DEAD_KEYS = {
    "» не найден",
    "» уже существует. Что сделать?",
    "Английский",
    "В папке уже есть",
    "Выбрать папку для сохранения грамот.",
    "Выбрать папку сохранения",
    "Выбрать шаблон",
    "Загружен список:",
    "Загрузить список ФИО",
    "Найдено: {visible} из {total}",
    "Найдены дубликаты (",
    "Ошибок:",
    "ПЕЧАТЬ",
    "ПОЛОЖЕНИЕ",
    "Правый клик: поставить точку (левый край блока)",
    "Правый клик: поставить точку (правый край блока)",
    "Правый клик: поставить точку (центр блока)",
    "Пропущено:",
    "Сколько ФИО в списке",
    "Сколько строк подходит под поиск",
    "Создано:",
    "Сохранение настроек",
    "Сохранить настройки перед выходом?",
    "ТЕКСТ",
    "Текст выходит за поля для печати у",
    "Удалено ранее созданных файлов:",
    "ФИО: 0",
    "ФИО: {count}",
    "Файл «",
    "Файлов создано:",
    "Цвет крестика",
    "Цвет полей для печати",
    "Цвет текста",
    "Шаблон",
    "Шрифт «",
    "Язык",
    "грамот:",
    "файл(ов) с такими именами.",
    "файл(ов), созданных AutoFill ранее?",
    "…и ещё",
}


def _norm(value: str) -> str:
    """Схлопывает любые пробелы: отступы в многострочных литералах не важны."""

    return " ".join(value.split())


def source_literals() -> set[str]:
    """Все строковые литералы исходников без самого словаря переводов.

    AST сам склеивает соседние литералы и раскрывает escape-последовательности,
    поэтому сравнение идёт с тем, что реально увидит tr() в рантайме.
    """

    values: set[str] = set()
    for path in _iter_sources():
        if path.name == "i18n_en.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                values.add(node.value)
    return values


def collect_tr_keys() -> set[str]:
    """Собирает все строковые литералы вызовов tr("...").

    AST автоматически склеивает соседние литералы ("a" "b") и учитывает
    переносы строк внутри строки - то, что реально увидит tr() в рантайме.
    """

    keys: set[str] = set()
    for path in _iter_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "tr"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                keys.add(node.args[0].value)
    return keys


@pytest.fixture
def ru_language():
    set_language("ru")
    yield
    set_language("ru")


class TestDictionaryCompleteness:
    def test_every_tr_literal_is_translated(self):
        missing = sorted(collect_tr_keys() - set(EN))
        assert not missing, f"Нет перевода для: {missing[:10]}"

    def test_no_new_dead_keys(self):
        # Часть переводов подставляется в tr() через переменные и склейки,
        # поэтому проверяем присутствие ключа среди литералов исходников.
        literals = source_literals()
        normalized = {_norm(value) for value in literals}
        dead = {
            key
            for key in EN
            if key not in literals and _norm(key) not in normalized
        }
        unknown = sorted(dead - KNOWN_DEAD_KEYS)
        assert not unknown, f"Мёртвые ключи без записи в KNOWN_DEAD_KEYS: {unknown}"

    def test_all_values_are_nonempty_strings(self):
        bad = [key for key, value in EN.items() if not isinstance(value, str) or not value.strip()]
        assert not bad, f"Пустые или не-строковые переводы: {bad[:5]}"

    def test_known_ui_strings_are_translated(self):
        for key in (
            "Основные",
            "Позиция",
            "Имя",
            "Вывод",
            "Настройки",
            "Живой предпросмотр",
            "Сгенерировать грамоты",
            "Обзор",
            "Сброс настроек",
        ):
            assert key in EN, f"Нет ключа «{key}»"
            assert EN[key] != key or key == "Обзор"  # «Обзор» совпадает допустимо


class TestTr:
    def test_ru_returns_source(self, ru_language):
        assert language() == "ru"
        assert not is_english()
        assert tr("Настройки") == "Настройки"

    def test_en_translates(self):
        set_language("en")
        assert is_english()
        assert tr("Настройки") == EN["Настройки"]

    def test_en_unknown_key_returns_source(self):
        set_language("en")
        assert tr("Такой строки точно нет 42") == "Такой строки точно нет 42"

    def test_language_invalid_falls_back_to_ru(self):
        set_language("de")
        assert language() == DEFAULT_LANGUAGE == "ru"
        assert not is_english()


class TestLanguageRegistry:
    def test_languages_known(self):
        assert set(LANGUAGES) == {"ru", "en"}
        assert all(isinstance(name, str) and name for name in LANGUAGES.values())
