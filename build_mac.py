"""Сборка macOS-версии AutoFill: бандл AutoFill.app и DMG-образ.

Запускается на macOS.  Скрипт можно запускать из любого каталога: все пути
считаются от корня репозитория.  Перед сборкой перекомпилируются
Qt-ресурсы, версия из ``core.version`` проставляется в Info.plist,
бандл подписывается ad-hoc сигнатурой и упаковывается в DMG с симлинком
на ``/Applications``.

Отличия от Windows-сборки (build.py):

- вместо ``--onefile`` собирается обычный .app-бандл — на macOS это
  стандартный дистрибутивный формат, а onefile замедляет старт;
- иконка — ``icons/app_icon.icns``;
- переводы Qt в wheel для macOS лежат в ``PySide6/Qt/translations``
  (в Windows — ``PySide6/translations``), путь определяется автоматически.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from build import compile_resources
from core.version import APP_NAME, __version__

ROOT = Path(__file__).resolve().parent


def _qt_translation_dir() -> Path | None:
    """Каталог штатных переводов Qt из установленного PySide6.

    Раскладка каталога зависит от платформы, поэтому проверяем оба
    варианта: ``PySide6/Qt/translations`` (wheel для macOS) и
    ``PySide6/translations`` (wheel для Windows).
    """

    try:
        import PySide6
    except ImportError:
        return None
    base = Path(PySide6.__file__).parent
    for candidate in (base / "Qt" / "translations", base / "translations"):
        if (candidate / "qtbase_ru.qm").is_file():
            return candidate
    return None


def set_bundle_version(bundle: Path) -> None:
    plist_path = bundle / "Contents" / "Info.plist"
    with open(plist_path, "rb") as handle:
        info = plistlib.load(handle)
    # PyInstaller по умолчанию пишет 0.0.0 и не создаёт CFBundleVersion;
    # правка plist рассекает подпись, поэтому переподписываем бандл ниже.
    info["CFBundleShortVersionString"] = __version__
    info["CFBundleVersion"] = __version__
    with open(plist_path, "wb") as handle:
        plistlib.dump(info, handle)
    print(f"Версия бандла: {__version__}")


def sign_bundle(bundle: Path) -> None:
    print("Ad-hoc подпись…")
    result = subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", str(bundle)],
        cwd=ROOT,
        check=False,
    )
    if result.returncode != 0:
        print("ОШИБКА ПОДПИСИ!")
        raise SystemExit(result.returncode)


def make_dmg(bundle: Path) -> Path | None:
    print("Упаковка DMG…")
    staging = ROOT / "build" / "dmg-staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    # symlinks=True обязателен: внутри .app фреймворки связаны симлинками
    # (Versions/Current -> A); по умолчанию copytree разыменовывает их,
    # и каждый Qt-фреймворк попадает в образ по 2-3 раза.
    shutil.copytree(bundle, staging / bundle.name, symlinks=True)
    os.symlink("/Applications", staging / "Applications")

    dmg_path = ROOT / "dist" / f"AutoFill-{__version__}-macOS.dmg"
    result = subprocess.run(
        [
            "hdiutil",
            "create",
            "-volname",
            APP_NAME,
            "-srcfolder",
            str(staging),
            "-ov",
            "-format",
            "UDZO",
            "-o",
            str(dmg_path),
        ],
        check=False,
    )
    if result.returncode != 0:
        print("ОШИБКА СОЗДАНИЯ DMG!")
        return None
    shutil.rmtree(staging)
    return dmg_path


def build_mac() -> int:
    print("=" * 60)
    print(f"СБОРКА AutoFill {__version__} (macOS)")
    print("=" * 60)

    if sys.platform != "darwin":
        print("Скрипт предназначен для macOS.")
        return 1
    if not compile_resources():
        return 1

    icns_path = ROOT / "icons" / "app_icon.icns"
    if not icns_path.is_file():
        print(f"Не найдена иконка: {icns_path}")
        return 1
    if not (ROOT / "style.qss").is_file():
        print("Не найден style.qss")
        return 1

    for folder in ("build", "dist"):
        target = ROOT / folder
        if target.exists():
            shutil.rmtree(target)
            print(f"Удалено: {target.name}")

    separator = os.pathsep
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--windowed",
        "--name",
        "AutoFill",
        "--icon",
        str(icns_path),
        "--osx-bundle-identifier",
        "com.tworker.autofill",
        "--add-data",
        f"{ROOT / 'style.qss'}{separator}.",
        "--hidden-import",
        "pypdf",
        "--collect-submodules",
        "fontTools",
        "--clean",
        "--noconfirm",
        str(ROOT / "main.py"),
    ]

    # Штатные переводы Qt нужны для русских диалогов цвета и файлов.
    translations_dir = _qt_translation_dir()
    if translations_dir is not None:
        for name in ("qtbase_ru.qm", "qtbase_en.qm", "qt_ru.qm", "qt_en.qm"):
            source = translations_dir / name
            if source.is_file():
                cmd[-3:-3] = [
                    "--add-data",
                    f"{source}{separator}PySide6/translations",
                ]
    else:
        print("Переводы Qt не найдены: диалоги останутся английскими")

    print("\nСборка…")
    result = subprocess.run(cmd, cwd=ROOT, check=False)
    if result.returncode != 0:
        print("\nОШИБКА СБОРКИ!")
        return result.returncode

    bundle = ROOT / "dist" / "AutoFill.app"
    if not bundle.is_dir():
        print(f"Бандл не создан: {bundle}")
        return 1

    set_bundle_version(bundle)
    sign_bundle(bundle)
    dmg_path = make_dmg(bundle)

    print("\n" + "=" * 60)
    print("СБОРКА УСПЕШНА")
    print("=" * 60)
    print(f"APP: {bundle}")
    if dmg_path is not None:
        print(f"DMG: {dmg_path}")
    return 0


if __name__ == "__main__":
    sys.exit(build_mac())
