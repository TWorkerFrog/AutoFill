from __future__ import annotations

import logging
import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

from PIL import ImageFont
from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QProcess,
    QStandardPaths,
    Qt,
    QThread,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.font_utils import ordered_style_names, resolve_font_path, scan_fonts
from core.generator import (
    GenerationJob,
    OutputConfig,
    RenderConfig,
    load_template,
    render_page,
)
from core.i18n import LANGUAGES, is_english, language, tr, translate_widget_tree
from core.name_format import format_name_lines, plural, resolve_auto_lines
from core.paths import (
    cleanup_manifest,
    ensure_output_dir,
    load_manifest,
    read_text_file,
    safe_pdf_stem,
    safe_stem_from_parts,
)
from core.screen_utils import get_window_size
from core.settings import AppSettings, SettingsStore
from core.text_render import check_text_bounds
from core.version import __version__
from core.windows_utils import is_windows_theme
from ui.collapsible import CollapsibleSection
from ui.color_field import ColorField, clamp_rgba
from ui.color_picker import color_format, set_color_format
from ui.message_dialog import MessageDialog
from ui.name_list import NameListEditor
from ui.point_picker import PointPickerDialog
from ui.preview_pane import PreviewPane
from ui.themed_dialogs import (
    apply_theme_tree,
    apply_title_bar,
    get_existing_directory,
    get_open_file_name,
    style_popup,
)
from ui.worker import GenerationWorker

log = logging.getLogger(__name__)


class DiplomaGenerator(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"AutoFill {__version__}")
        width, height = get_window_size(self, 0.68, 0.82)
        self.resize(max(980, width), max(720, height))
        self.setMinimumSize(900, 640)

        self.settings_store = SettingsStore()
        settings = self.settings_store.load()

        self.template_path = settings.template_path
        self.font_path = settings.font_path
        self.selected_font_family = settings.selected_font_family
        self.selected_font_style = settings.selected_font_style
        self.text_color = tuple(settings.text_color)
        self.safe_area_color = tuple(settings.safe_area_color)
        self.marker_color = tuple(settings.marker_color)
        self.current_theme = self._resolve_theme(settings.theme)

        self.fonts_data = scan_fonts()
        self._font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._template_cache: tuple[tuple[str, int, int], object, float] | None = None
        self.preview_image = None

        self._worker: GenerationWorker | None = None
        self._thread: QThread | None = None
        self._loading_settings = False
        self._restarting = False

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(220)
        self._preview_timer.timeout.connect(self.update_live_preview)

        self.create_ui()
        self.apply_settings(settings)
        translate_widget_tree(self)
        self._connect_preview_signals()
        self._apply_theme(self.current_theme)
        self._update_generate_button()
        self._cancel_shortcut = QShortcut(QKeySequence("Esc"), self)
        self._cancel_shortcut.setContext(Qt.WindowShortcut)
        self._cancel_shortcut.activated.connect(self.cancel_generation)
        QTimer.singleShot(0, self.update_live_preview)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Нативный заголовок можно перекрасить только после создания HWND.
        self._apply_theme(self.current_theme)
        self._place_help_button()
        # Соотношение колонок задаём отложенно: первая укладка лейаута
        # срабатывает уже после showEvent и перебивает прямой setSizes.
        if getattr(self, "_initial_splitter_pending", False):
            QTimer.singleShot(0, self._apply_initial_splitter_ratio)

    def _apply_initial_splitter_ratio(self) -> None:
        """Первое открытие: предпросмотр занимает ~45% ширины сплиттера
        (как в эталонном макете), остальное — колонка настроек."""

        if not getattr(self, "_initial_splitter_pending", False):
            return
        self._initial_splitter_pending = False
        available = self.main_splitter.width()
        if available < 100:
            return
        preview = max(self.preview_pane.minimumWidth(), round(available * 0.45))
        preview_max = max(
            self.preview_pane.minimumWidth(),
            available - self._settings_column_min(),
        )
        preview = min(preview, preview_max)
        self._initial_preview_target = preview
        self.main_splitter.setSizes([available - preview, preview])
        self._clamp_preview_splitter()
        # Укладка лейаута и первый рендер предпросмотра могут перекроить
        # сплиттер уже после setSizes — проверяем устойку и повторяем.
        QTimer.singleShot(250, self._ensure_initial_splitter_ratio)

    def _ensure_initial_splitter_ratio(self) -> None:
        """Возвращает стартовое соотношение, если его перекроил лейаут.
        Ручное перетаскивание пользователя важнее, не трогаем."""

        target = getattr(self, "_initial_preview_target", 0)
        if not target or getattr(self, "_splitter_touched", False):
            return
        sizes = self.main_splitter.sizes()
        if len(sizes) == 2 and abs(sizes[1] - target) > 2:
            available = self.main_splitter.width()
            self.main_splitter.setSizes([available - target, target])

    def _on_main_splitter_moved(self, *_args) -> None:
        self._splitter_touched = True
        self._clamp_preview_splitter()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._clamp_preview_splitter()

    def _settings_column_min(self) -> int:
        """Минимальная ширина колонки настроек: уже её предпросмотр
        отъедать не может ни при каком перетаскивании.  Обёртки страниц
        (QScrollArea) занижают минимум, поэтому считаем по страницам
        вкладок — самый широкий контент (ряд «Шаблон и шрифт») и есть
        предел."""

        hints = [self.tabs.minimumSizeHint().width()]
        for index in range(self.tabs.count()):
            page = self.tabs.widget(index)
            if page is None:
                continue
            # Страница обёрнута в QScrollArea: её собственный минимум
            # занижен, берём минимум внутренней страницы с контентом.
            inner = page.findChild(QWidget, "tab_page") or page
            hints.append(inner.minimumSizeHint().width())
        return max(hints + [460])

    def _clamp_preview_splitter(self) -> None:
        """Предпросмотр может расти до конца минимальной колонки настроек,
        но не дальше — остаток всегда уходит колонке настроек.
        Программный setSizes не порождает splitterMoved, поэтому клэмп
        вызывается и на изменении размера окна."""

        sizes = self.main_splitter.sizes()
        if len(sizes) != 2:
            return
        available = self.main_splitter.width()
        preview_max = max(
            self.preview_pane.minimumWidth(),
            available - self._settings_column_min(),
        )
        if sizes[1] > preview_max:
            self.main_splitter.setSizes([available - preview_max, preview_max])

    def eventFilter(self, watched, event) -> bool:
        if watched is self.tabs and event.type() == QEvent.Resize:
            self._place_help_button()
        return super().eventFilter(watched, event)

    def _place_help_button(self) -> None:
        button = getattr(self, "help_btn", None)
        if button is None:
            return
        margin = 6
        x = max(0, self.tabs.width() - button.width() - margin)
        y = max(0, (self.tabs.tabBar().height() - button.height()) // 2)
        button.move(x, y)
        button.raise_()

    # ------------------------------------------------------------------
    # Построение интерфейса
    # ------------------------------------------------------------------
    def create_ui(self) -> None:
        self._build_actions()

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(20, 20, 20, 18)
        main_layout.setSpacing(18)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setObjectName("main_splitter")
        self.tabs = QTabWidget()
        self.tabs.setObjectName("main_tabs")
        self.tabs.setMinimumWidth(560)
        self.tabs.tabBar().setExpanding(False)
        self.tab_main = QWidget()
        self.tab_position = QWidget()
        self.tab_format = QWidget()
        self.tab_output = QWidget()
        self.tab_settings = QWidget()
        self.tabs.addTab(self._wrap_tab(self.tab_main), "Основные")
        self.tabs.addTab(self._wrap_tab(self.tab_position), "Позиция")
        self.tabs.addTab(self._wrap_tab(self.tab_format), "Имя")
        self.tabs.addTab(self._wrap_tab(self.tab_output), "Вывод")
        self.tabs.addTab(self._wrap_tab(self.tab_settings), "Настройки")

        help_btn = QPushButton("?", self.tabs)
        help_btn.setObjectName("help_btn")
        help_btn.setFixedSize(26, 26)
        help_btn.setToolTip("Инструкция")
        help_btn.clicked.connect(self.show_help)
        self.help_btn = help_btn
        self.tabs.installEventFilter(self)

        self.main_splitter.addWidget(self.tabs)

        self.preview_pane = PreviewPane()
        self.preview_pane.setMinimumWidth(280)
        self.preview_pane.openRequested.connect(self.open_preview)
        self.main_splitter.addWidget(self.preview_pane)
        self.main_splitter.splitterMoved.connect(self._on_main_splitter_moved)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.setCollapsible(1, False)
        # Стартовое соотношение колонок (55:45) выставляется после показа
        # окна; сохранённые в настройках размеры подменяют его в
        # apply_settings.
        self._initial_splitter_pending = True
        self._initial_preview_target = 0
        self._splitter_touched = False
        main_layout.addWidget(self.main_splitter, 1)

        self.build_tab_main()
        self.build_tab_position()
        self.build_tab_format()
        self.build_tab_output()
        self.build_tab_settings()

        bottom = QFrame()
        bottom.setObjectName("action_bar")
        bottom_layout = QHBoxLayout(bottom)
        bottom_layout.setContentsMargins(14, 10, 14, 10)
        bottom_layout.setSpacing(12)

        self.status_label = QLabel("Готов к работе")
        self.status_label.setObjectName("status_label")
        bottom_layout.addWidget(self.status_label, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(220)
        self.progress_bar.setVisible(False)
        self.progress_bar.setTextVisible(True)
        bottom_layout.addWidget(self.progress_bar)

        self.cancel_btn = QPushButton("Отмена")
        self.cancel_btn.setObjectName("danger_btn")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self.cancel_generation)
        bottom_layout.addWidget(self.cancel_btn)

        self.open_dir_btn = QPushButton("Открыть папку")
        self.open_dir_btn.setObjectName("link_btn")
        self.open_dir_btn.setVisible(False)
        self.open_dir_btn.clicked.connect(self.open_output_dir)
        bottom_layout.addWidget(self.open_dir_btn)

        self.generate_btn = QPushButton("Сгенерировать грамоты")
        self.generate_btn.setObjectName("primary_btn")
        self.generate_btn.setMinimumWidth(230)
        self.generate_btn.clicked.connect(self.generate_all)
        bottom_layout.addWidget(self.generate_btn)

        main_layout.addWidget(bottom)

    def _build_actions(self) -> None:
        """Горячие клавиши без отдельной строки меню.

        Действия дублируются кнопками на вкладках, поэтому визуальное меню
        только отнимает место.  QAction добавляем прямо в окно, чтобы
        продолжили работать Ctrl+O, F5 и остальные сочетания.
        """

        action_template = QAction("Выбрать шаблон…", self)
        action_template.setShortcut(QKeySequence("Ctrl+O"))
        action_template.triggered.connect(self.choose_template)
        self.addAction(action_template)

        action_names = QAction("Загрузить список ФИО…", self)
        action_names.setShortcut(QKeySequence("Ctrl+Shift+O"))
        action_names.triggered.connect(self.load_names_file)
        self.addAction(action_names)

        action_output = QAction("Выбрать папку сохранения…", self)
        action_output.triggered.connect(self.choose_output_dir)
        self.addAction(action_output)

        action_quit = QAction("Выход", self)
        action_quit.setShortcut(QKeySequence("Ctrl+Q"))
        action_quit.triggered.connect(self.close)
        self.addAction(action_quit)

        self.action_preview = QAction("Редактор грамоты", self)
        self.action_preview.setShortcut(QKeySequence("F5"))
        self.action_preview.triggered.connect(self.open_preview)
        self.addAction(self.action_preview)

        self.action_generate = QAction("Сгенерировать", self)
        self.action_generate.setShortcut(QKeySequence("Ctrl+G"))
        self.action_generate.triggered.connect(self.generate_all)
        self.addAction(self.action_generate)

    def _wrap_tab(self, page: QWidget) -> QScrollArea:
        page.setObjectName("tab_page")
        scroll = QScrollArea()
        scroll.setObjectName("tab_scroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        # Если колонка всё же станет уже содержимого, лучше показать
        # горизонтальную прокрутку, чем молча обрезать поля под предпросмотром.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setWidget(page)
        return scroll

    def build_tab_main(self) -> None:
        layout = QVBoxLayout(self.tab_main)
        layout.setContentsMargins(0, 16, 0, 16)
        layout.setSpacing(14)

        source_group = QGroupBox("Шаблон и шрифт")
        grid = QGridLayout(source_group)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(1, 1)

        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Путь до файла с грамотой (JPG/PNG)…")
        self.template_edit.setMinimumWidth(0)
        self.template_edit.textChanged.connect(self._on_template_changed)
        template_label = QLabel("Шаблон:")
        grid.addWidget(template_label, 0, 0)
        grid.addWidget(self.template_edit, 0, 1, 1, 2)
        btn_template = QPushButton("Обзор")
        btn_template.setObjectName("link_btn")
        btn_template.setToolTip("Выбрать файл шаблона грамоты (JPG или PNG).")
        btn_template.clicked.connect(self.choose_template)
        grid.addWidget(btn_template, 0, 3)

        self.font_edit = QLineEdit()
        self.font_edit.setPlaceholderText("Название шрифта или путь к TTF/OTF…")
        self.font_edit.setMinimumWidth(0)
        self.font_edit.textChanged.connect(self._on_font_text_changed)
        self.font_edit.returnPressed.connect(self.normalize_font_input)
        self.font_edit.editingFinished.connect(self.normalize_font_input)
        font_label = QLabel("Шрифт:")
        grid.addWidget(font_label, 1, 0)

        # Поле и список начертаний в одном контейнере: когда начертание одно
        # и список скрыт, поле дотягивается до «Обзор» наравне с шаблоном.
        font_row = QWidget()
        font_row_layout = QHBoxLayout(font_row)
        font_row_layout.setContentsMargins(0, 0, 0, 0)
        font_row_layout.setSpacing(10)
        font_row_layout.addWidget(self.font_edit, 1)

        self.style_combo = QComboBox()
        # 150 px: длинные начертания вроде «ExtraLight Italic» влезают целиком,
        # но при сжатии колонки список может уступить место полю шрифта.
        self.style_combo.setMinimumWidth(110)
        self.style_combo.setMaximumWidth(150)
        self.style_combo.currentTextChanged.connect(self._on_style_changed)
        font_row_layout.addWidget(self.style_combo)
        grid.addWidget(font_row, 1, 1, 1, 2)

        btn_font_file = QPushButton("Обзор")
        btn_font_file.setObjectName("link_btn")
        btn_font_file.setToolTip("Выбрать файл шрифта TTF или OTF.")
        btn_font_file.clicked.connect(self.choose_font_file)
        grid.addWidget(btn_font_file, 1, 3)

        self.completer = QCompleter(sorted(self.fonts_data.keys()))
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.font_edit.setCompleter(self.completer)
        self.apply_theme_to_completer(self.completer)

        style_row = QWidget()
        # Два ряда вместо одного: при узкой колонке настроек (окно 900 px)
        # ряд «Размер / Цвет / Интервал» больше не вылезает за границы и не
        # обрезается соседним предпросмотром.
        style_layout = QGridLayout(style_row)
        style_layout.setContentsMargins(0, 0, 0, 0)
        style_layout.setHorizontalSpacing(10)
        style_layout.setVerticalSpacing(10)
        style_layout.setColumnStretch(4, 1)
        size_label = QLabel("Размер:")
        label_width = max(
            template_label.sizeHint().width(),
            font_label.sizeHint().width(),
            size_label.sizeHint().width(),
        )
        grid.setColumnMinimumWidth(0, label_width)
        size_label.setFixedWidth(label_width)
        style_layout.addWidget(size_label, 0, 0)
        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(1, 2000)
        self.font_size_spin.setValue(100)
        self.font_size_spin.setFixedWidth(96)
        style_layout.addWidget(self.font_size_spin, 0, 1)

        color_label = QLabel("Цвет:")
        color_label.setFixedWidth(label_width)
        style_layout.addWidget(color_label, 0, 2)
        # Ряд цвета по рефу Figma: второй в строке, высота - как у соседей.
        self.color_preview = ColorField(
            tuple(self.text_color),
            title="Выбрать цвет текста",
        )
        self.color_preview.setFixedWidth(200)
        self.color_preview.match_height(self.font_size_spin)
        self.color_preview.changed.connect(self._on_text_color_changed)
        self._set_color_preview(self.text_color)
        style_layout.addWidget(self.color_preview, 0, 3)

        letter_label = QLabel("Интервал:")
        letter_label.setToolTip("Межбуквенный интервал")
        style_layout.addWidget(letter_label, 1, 0)
        self.letter_spacing_spin = QSpinBox()
        self.letter_spacing_spin.setRange(-20, 200)
        self.letter_spacing_spin.setValue(0)
        self.letter_spacing_spin.setFixedWidth(96)
        style_layout.addWidget(self.letter_spacing_spin, 1, 1)
        grid.addWidget(style_row, 2, 0, 1, 4)
        layout.addWidget(source_group)

        self.names_editor = NameListEditor(
            "Список ФИО (каждая строка: один человек)",
            "Иванов Иван Иванович\nПетров Пётр Петрович\n…",
            show_load=True,
        )
        self.names_editor.load_button.clicked.connect(self.load_names_file)
        self.names_editor.load_button.setToolTip(
            "Загрузить список ФИО из текстового файла: одна строка - один человек."
        )
        self.names_editor.clear_button.setToolTip("Очистить список ФИО.")
        self.names_editor.changed.connect(self._on_names_changed)

        self.excluded_editor = NameListEditor(
            "Исключения (не влезли в поля для печати или пропущены)",
            "Иванов Иван Иванович",
            show_load=False,
            show_header=False,
        )
        move_button = QPushButton("Перенести в основной список")
        move_button.setObjectName("link_btn")
        move_button.setToolTip(
            "Вернуть исключённые ФИО в основной список: добавить недостающие "
            "или заменить список целиком."
        )
        move_button.clicked.connect(self.move_excluded_to_main)
        self.excluded_editor.buttons_layout.addWidget(move_button)

        self.ask_before_move = QCheckBox("Спрашивать перед переносом исключений")
        self.ask_before_move.setToolTip(
            "Показывать выбор «добавить недостающие» или «заменить список» "
            "перед переносом исключений."
        )
        self.ask_before_move.setChecked(True)
        self.excluded_editor.layout().addWidget(self.ask_before_move)

        self.excluded_section = CollapsibleSection("Исключения", self.excluded_editor)
        self.excluded_section.setVisible(False)

        self.names_splitter = QSplitter(Qt.Vertical)
        self.names_splitter.addWidget(self.names_editor)
        self.names_splitter.addWidget(self.excluded_section)
        self.names_splitter.setSizes([390, 0])
        self.names_splitter.setChildrenCollapsible(False)
        self.excluded_editor.countChanged.connect(self._on_excluded_count_changed)
        layout.addWidget(self.names_splitter, 1)

    def build_tab_position(self) -> None:
        layout = QVBoxLayout(self.tab_position)
        layout.setContentsMargins(0, 16, 0, 16)
        layout.setSpacing(14)

        align_group = QGroupBox("Привязка блока")
        align_layout = QVBoxLayout(align_group)
        align_layout.setSpacing(12)
        align_row = QHBoxLayout()
        align_row.addWidget(QLabel("Выравнивание строк:"))
        self.align_group = QButtonGroup(self)
        self.rb_left = QRadioButton("По левому краю")
        self.rb_center = QRadioButton("По центру")
        self.rb_right = QRadioButton("По правому краю")
        self.rb_left.setChecked(True)
        tips = {
            "По левому краю": "Строки начинаются от левой границы блока.",
            "По центру": "Строки выравниваются по центру блока.",
            "По правому краю": "Строки заканчиваются у правой границы блока.",
        }
        for button in (self.rb_left, self.rb_center, self.rb_right):
            button.setToolTip(tips[button.text()])
            self.align_group.addButton(button)
            align_row.addWidget(button)
        align_row.addStretch()
        align_layout.addLayout(align_row)

        coords = QGridLayout()
        coords.setHorizontalSpacing(10)
        coords.setVerticalSpacing(10)
        coords.addWidget(QLabel("X:"), 0, 0)
        self.x_edit = QSpinBox()
        self.x_edit.setRange(0, 100000)
        self.x_edit.setFixedWidth(96)
        self.x_edit.setToolTip("Координата X левого края блока текста в пикселях.")
        coords.addWidget(self.x_edit, 0, 1)
        self.x_auto_check = QCheckBox("Автоцентр по X")
        self.x_auto_check.setToolTip(
            "Автоматически центрировать блок текста по горизонтали. "
            "Снимите галочку, чтобы задать X вручную."
        )
        self.x_auto_check.setChecked(True)
        self.x_auto_check.toggled.connect(self._on_auto_toggled)
        coords.addWidget(self.x_auto_check, 0, 2)

        coords.addWidget(QLabel("Y:"), 1, 0)
        self.y_edit = QSpinBox()
        self.y_edit.setRange(0, 100000)
        self.y_edit.setFixedWidth(96)
        self.y_edit.setToolTip("Координата Y верхнего края блока текста в пикселях.")
        coords.addWidget(self.y_edit, 1, 1)
        self.y_auto_check = QCheckBox("Автоцентр по Y")
        self.y_auto_check.setToolTip(
            "Автоматически центрировать блок текста по вертикали. "
            "Снимите галочку, чтобы задать Y вручную."
        )
        self.y_auto_check.setChecked(True)
        self.y_auto_check.toggled.connect(self._on_auto_toggled)
        coords.addWidget(self.y_auto_check, 1, 2)
        coords.setColumnStretch(3, 1)
        align_layout.addLayout(coords)
        layout.addWidget(align_group)

        offset_group = QGroupBox("Смещение и интервалы")
        # Общая сетка вместо QFormLayout: колонка меток одна на все строки,
        # поэтому спины X и интервала выстроены вертикально.
        offset_grid = QGridLayout(offset_group)
        offset_grid.setContentsMargins(0, 0, 0, 0)
        offset_grid.setHorizontalSpacing(10)
        offset_grid.setVerticalSpacing(12)

        offset_label = QLabel("Сдвиг блока:")
        interval_label = QLabel("Межстрочный интервал:")
        label_width = max(offset_label.sizeHint().width(), interval_label.sizeHint().width())
        offset_grid.setColumnMinimumWidth(0, label_width)
        offset_grid.addWidget(offset_label, 0, 0)

        offset_grid.addWidget(QLabel("X:"), 0, 1)
        self.x_offset_spin = QSpinBox()
        self.x_offset_spin.setRange(-100000, 100000)
        self.x_offset_spin.setFixedWidth(96)
        self.x_offset_spin.setToolTip(
            "Сдвиг блока текста вправо или влево относительно выбранной позиции."
        )
        offset_grid.addWidget(self.x_offset_spin, 0, 2)
        offset_grid.setColumnMinimumWidth(3, 18)
        offset_grid.addWidget(QLabel("Y:"), 0, 4)
        self.y_offset_spin = QSpinBox()
        self.y_offset_spin.setRange(-100000, 100000)
        self.y_offset_spin.setFixedWidth(96)
        self.y_offset_spin.setToolTip(
            "Сдвиг блока текста вверх или вниз относительно выбранной позиции."
        )
        offset_grid.addWidget(self.y_offset_spin, 0, 5)
        offset_grid.setColumnStretch(6, 1)

        offset_grid.addWidget(interval_label, 1, 0)
        self.line_spacing_spin = QSpinBox()
        self.line_spacing_spin.setRange(0, 500)
        self.line_spacing_spin.setValue(0)
        self.line_spacing_spin.setToolTip(
            "Дополнительное расстояние между строками ФИО в пикселях."
        )
        # Та же компактная ширина, что у поля «Размер» на вкладке «Основные».
        self.line_spacing_spin.setFixedWidth(96)
        offset_grid.addWidget(self.line_spacing_spin, 1, 2)
        layout.addWidget(offset_group)

        buttons = QHBoxLayout()
        pick_btn = QPushButton("Открыть редактор")
        pick_btn.setObjectName("secondary_btn")
        pick_btn.setToolTip(
            "Открыть редактор грамоты: точная позиция маркера, границы полей "
            "и подсказки по управлению."
        )
        pick_btn.clicked.connect(self.open_preview)
        buttons.addWidget(pick_btn)
        reset_btn = QPushButton("Сбросить позицию")
        reset_btn.setObjectName("link_btn")
        reset_btn.setToolTip(
            "Вернуть автоцентровку и нулевые смещения блока текста."
        )
        reset_btn.clicked.connect(self.reset_position)
        buttons.addWidget(reset_btn)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()

    def build_tab_format(self) -> None:
        layout = QVBoxLayout(self.tab_format)
        layout.setContentsMargins(0, 16, 0, 16)
        layout.setSpacing(14)

        mode_group = QGroupBox("Режим формирования ФИО")
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(10)
        self.name_mode_group = QButtonGroup(self)
        modes = [
            (
                "В одну строку",
                "single_line",
                "Все слова ФИО на одной строке.",
            ),
            (
                "Фамилия / Имя Отчество",
                "split_surname",
                "Фамилия на первой строке, имя и отчество на второй.",
            ),
            (
                "Каждое слово отдельно",
                "split_all",
                "Каждое слово ФИО на своей строке.",
            ),
            (
                "Свой вариант (сколько слов на первой строке)",
                "custom",
                "Первые N слов на первой строке, остальные на следующих. "
                "Число N задаётся в поле ниже.",
            ),
            (
                "Авто (по доступной ширине)",
                "auto",
                "Строки переносятся автоматически по словам, чтобы текст "
                "помещался в поля для печати с учётом шрифта.",
            ),
        ]
        for text, value, tooltip in modes:
            radio = QRadioButton(text)
            radio.setProperty("mode", value)
            radio.setToolTip(tooltip)
            self.name_mode_group.addButton(radio)
            mode_layout.addWidget(radio)
            if value == "single_line":
                radio.setChecked(True)
        layout.addWidget(mode_group)

        params_group = QGroupBox("Параметры переноса")
        params_form = QFormLayout(params_group)
        params_form.setVerticalSpacing(12)
        self.split_after_spin = QSpinBox()
        self.split_after_spin.setRange(1, 30)
        self.split_after_spin.setValue(1)
        self.split_after_spin.setFixedWidth(96)
        self.split_after_spin.setToolTip(
            "Сколько первых слов ФИО оставить на первой строке. "
            "Работает только в режиме «Свой вариант»."
        )
        params_form.addRow("Слов на первой строке:", self.split_after_spin)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 100000)
        self.margin_spin.setToolTip(
            "Отступ от краёв шаблона, внутри которого текст считается "
            "безопасным. Используется в режиме «Авто» и при проверке границ."
        )
        # 36 px по умолчанию: у шаблонов обычно есть технические поля,
        # и без запаса текст сразу «вылезает» за границы.
        self.margin_spin.setValue(36)
        self.margin_spin.setFixedWidth(96)
        params_form.addRow("Поля для печати:", self.margin_spin)
        layout.addWidget(params_group)

        hint = QLabel(
            "В режиме «Авто» текст переносится по словам на любое число строк "
            "с учётом выбранного шрифта и полей для печати. Тестовое ФИО "
            "короткое и помещается в одну строку. Чтобы увидеть перенос, "
            "выберите «Свой текст» на вкладке «Вывод» и введите длинное ФИО. "
            "Проверка границ учитывает смещения и вертикальные края."
        )
        hint.setWordWrap(True)
        hint.setObjectName("hint_label")
        layout.addWidget(hint)
        layout.addStretch()

    def build_tab_output(self) -> None:
        layout = QVBoxLayout(self.tab_output)
        layout.setContentsMargins(0, 16, 0, 16)
        layout.setSpacing(14)

        format_group = QGroupBox("Формат")
        format_layout = QVBoxLayout(format_group)
        format_layout.setSpacing(10)
        self.format_group = QButtonGroup(self)
        self.rb_png = QRadioButton("PNG: отдельный файл для каждого ФИО")
        self.rb_png.setToolTip(
            "Сохранить каждую грамоту отдельной картинкой PNG."
        )
        self.rb_pdf = QRadioButton("PDF")
        self.rb_pdf.setToolTip(
            "Сохранить грамоты в PDF: по файлу на человека или одним общим файлом."
        )
        self.rb_pdf.setChecked(True)
        self.format_group.addButton(self.rb_png)
        self.format_group.addButton(self.rb_pdf)
        format_layout.addWidget(self.rb_png)
        format_layout.addWidget(self.rb_pdf)

        pdf_row = QHBoxLayout()
        pdf_row.addWidget(QLabel("PDF:"))
        self.pdf_mode_group = QButtonGroup(self)
        self.rb_multi = QRadioButton("Каждому свой файл")
        self.rb_multi.setToolTip("Создать отдельный PDF для каждого ФИО.")
        self.rb_single = QRadioButton("Один общий PDF")
        self.rb_single.setToolTip(
            "Собрать все грамоты в один PDF. Имя файла задаётся ниже."
        )
        self.rb_multi.setChecked(True)
        self.pdf_mode_group.addButton(self.rb_multi)
        self.pdf_mode_group.addButton(self.rb_single)
        pdf_row.addWidget(self.rb_multi)
        pdf_row.addWidget(self.rb_single)
        pdf_row.addStretch()
        format_layout.addLayout(pdf_row)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Имя общего PDF:"))
        self.pdf_name_edit = QLineEdit("Все_грамоты")
        name_row.addWidget(self.pdf_name_edit, 1)
        format_layout.addLayout(name_row)
        layout.addWidget(format_group)

        output_group = QGroupBox("Сохранение")
        output_layout = QVBoxLayout(output_group)
        output_layout.setSpacing(10)
        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("Папка:"))
        self.output_dir_edit = QLineEdit(self._default_output_dir())
        dir_row.addWidget(self.output_dir_edit, 1)
        browse_btn = QPushButton("Обзор")
        browse_btn.setObjectName("link_btn")
        browse_btn.clicked.connect(self.choose_output_dir)
        dir_row.addWidget(browse_btn)
        output_layout.addLayout(dir_row)

        self.cleanup_previous_check = QCheckBox(
            "Удалить файлы, созданные AutoFill при прошлых генерациях"
        )
        self.cleanup_previous_check.setToolTip(
            "AutoFill запоминает созданные им файлы в манифесте "
            ".autofill-manifest.json внутри папки вывода. Удаляются только они: "
            "шаблон, ваши и чужие файлы, а также папки не затрагиваются."
        )
        output_layout.addWidget(self.cleanup_previous_check)

        self.preview_check = QCheckBox("Открывать редактор перед генерацией")
        self.preview_check.setToolTip(
            "Показывать окно редактора с грамотой перед каждым запуском "
            "генерации. Живой предпросмотр при этом уже работает справа."
        )
        # Живой предпросмотр уже показывает ту же грамоту, поэтому модальное
        # окно перед генерацией по умолчанию выключено. Кому нужна финальная
        # проверка, включают галочку один раз: выбор сохраняется.
        self.preview_check.setChecked(False)
        output_layout.addWidget(self.preview_check)
        layout.addWidget(output_group)

        preview_group = QGroupBox("Текст в редакторе")
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setSpacing(10)
        self.preview_group = QButtonGroup(self)
        self.rb_preview_test = QRadioButton("Тестовое имя (Иванов Иван Иванович)")
        self.rb_preview_test.setToolTip(
            "Показывать в редакторе стандартное тестовое ФИО."
        )
        self.rb_preview_longest = QRadioButton("Самое длинное из списка")
        self.rb_preview_longest.setToolTip(
            "Показывать ФИО с самым длинным текстом из списка."
        )
        self.rb_preview_custom = QRadioButton("Свой текст:")
        self.rb_preview_custom.setToolTip(
            "Показывать в редакторе произвольный текст из поля ниже."
        )
        self.rb_preview_test.setChecked(True)
        for button in (self.rb_preview_test, self.rb_preview_longest, self.rb_preview_custom):
            self.preview_group.addButton(button)
            preview_layout.addWidget(button)
        self.preview_custom_edit = QLineEdit()
        self.preview_custom_edit.setPlaceholderText("Иванов Иван Иванович")
        preview_layout.addWidget(self.preview_custom_edit)
        layout.addWidget(preview_group)
        layout.addStretch()

        self.rb_png.toggled.connect(self._update_output_controls)
        self.rb_pdf.toggled.connect(self._update_output_controls)
        self.rb_multi.toggled.connect(self._update_output_controls)
        self.rb_single.toggled.connect(self._update_output_controls)

    def build_tab_settings(self) -> None:
        layout = QVBoxLayout(self.tab_settings)
        layout.setContentsMargins(0, 16, 0, 16)
        layout.setSpacing(14)

        theme_group = QGroupBox("Тема оформления")
        theme_layout = QVBoxLayout(theme_group)
        theme_layout.setSpacing(10)
        self.theme_group = QButtonGroup(self)
        self.rb_dark = QRadioButton("Тёмная")
        self.rb_dark.setToolTip("Всегда использовать тёмное оформление.")
        self.rb_light = QRadioButton("Светлая")
        self.rb_light.setToolTip("Всегда использовать светлое оформление.")
        self.rb_system = QRadioButton("Системная")
        self.rb_system.setToolTip(
            "Следовать теме Windows: светлая или тёмная выбирается автоматически."
        )
        for button in (self.rb_dark, self.rb_light, self.rb_system):
            self.theme_group.addButton(button)
            theme_layout.addWidget(button)
            button.toggled.connect(self.change_theme)
        layout.addWidget(theme_group)

        language_group = QGroupBox("Язык интерфейса")
        language_layout = QHBoxLayout(language_group)
        language_layout.setSpacing(10)
        self.language_combo = QComboBox()
        self.language_combo.setToolTip(
            "Язык интерфейса. Новый язык применяется после перезапуска."
        )
        for code, label in LANGUAGES.items():
            self.language_combo.addItem(label, code)
        current = language()
        index = self.language_combo.findData(current)
        self.language_combo.setCurrentIndex(max(0, index))
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        language_layout.addWidget(self.language_combo, 1)
        layout.addWidget(language_group)

        about_group = QGroupBox("О программе")
        about_layout = QVBoxLayout(about_group)
        about_layout.setSpacing(10)
        about_layout.addWidget(QLabel(f"AutoFill {__version__}"))
        about_layout.addWidget(QLabel("Авторы: Alexey «TWorker» Zhaliy, Maxim «jojer» Odincov"))
        about_layout.addWidget(QLabel("Polyform Noncommercial License 1.0.0"))
        buttons = QHBoxLayout()
        help_btn = QPushButton("Инструкция")
        help_btn.setObjectName("link_btn")
        help_btn.clicked.connect(self.show_help)
        buttons.addWidget(help_btn)
        license_btn = QPushButton("Лицензия")
        license_btn.setObjectName("link_btn")
        license_btn.clicked.connect(self.show_license)
        buttons.addWidget(license_btn)
        buttons.addStretch()
        about_layout.addLayout(buttons)
        layout.addWidget(about_group)

        path_group = QGroupBox("Файлы настроек")
        path_layout = QVBoxLayout(path_group)
        path_layout.setSpacing(10)
        path_label = QLabel(str(self.settings_store.path))
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_layout.addWidget(path_label)
        save_btn = QPushButton("Сохранить настройки сейчас")
        save_btn.setObjectName("link_btn")
        save_btn.clicked.connect(self.save_settings)
        path_layout.addWidget(save_btn)
        reset_btn = QPushButton("Сбросить настройки")
        reset_btn.setObjectName("secondary_btn")
        reset_btn.setToolTip(
            "Вернуть все настройки к значениям по умолчанию. "
            "Язык интерфейса и положение окна останутся прежними."
        )
        reset_btn.clicked.connect(self.reset_settings)
        path_layout.addWidget(reset_btn)
        layout.addWidget(path_group)
        layout.addStretch()

    # ------------------------------------------------------------------
    # Настройки
    # ------------------------------------------------------------------
    @staticmethod
    def _set_path_text(edit: QLineEdit, text: str) -> None:
        """Показывает начало длинного пути, а не только его хвост."""

        edit.setText(text)
        edit.setCursorPosition(0)

    def apply_settings(self, settings: AppSettings) -> None:
        self._loading_settings = True
        # Формат ввода цвета: пикер и все поля перестраиваются под него.
        set_color_format(settings.color_input_format)
        try:
            self.template_path = settings.template_path
            self._set_path_text(self.template_edit, settings.template_path)

            self.font_path = settings.font_path
            self.selected_font_family = settings.selected_font_family
            self.selected_font_style = settings.selected_font_style
            self.font_edit.blockSignals(True)
            if settings.font_path:
                self._set_path_text(self.font_edit, settings.font_path)
                self.style_combo.clear()
                self.style_combo.setVisible(False)
            elif settings.selected_font_family:
                self.font_edit.setText(settings.selected_font_family)
                self.font_edit.setCursorPosition(0)
                self.apply_font_family(settings.selected_font_family, settings.selected_font_style)
            else:
                self.font_edit.clear()
            self.font_edit.blockSignals(False)

            self.font_size_spin.setValue(settings.font_size)
            self.letter_spacing_spin.setValue(settings.letter_spacing)
            self.text_color = tuple(settings.text_color)
            self.safe_area_color = tuple(settings.safe_area_color)
            self.marker_color = tuple(settings.marker_color)
            self._set_color_preview(self.text_color)

            self.x_edit.setValue(settings.x)
            self.y_edit.setValue(settings.y)
            self.x_auto_check.setChecked(settings.x_auto)
            self.y_auto_check.setChecked(settings.y_auto)
            self.x_offset_spin.setValue(settings.x_offset)
            self.y_offset_spin.setValue(settings.y_offset)
            self.line_spacing_spin.setValue(settings.line_spacing)
            self.margin_spin.setValue(settings.margin)

            align = {"left": self.rb_left, "center": self.rb_center, "right": self.rb_right}.get(settings.align, self.rb_left)
            align.setChecked(True)
            self._set_name_mode(settings.name_mode)
            self.split_after_spin.setValue(settings.split_after)

            output_dir = settings.output_dir
            if not output_dir or not Path(output_dir).is_absolute():
                output_dir = self._default_output_dir()
            self._set_path_text(self.output_dir_edit, output_dir)

            if settings.output_format == "png":
                self.rb_png.setChecked(True)
            else:
                self.rb_pdf.setChecked(True)
            if settings.pdf_mode == "single":
                self.rb_single.setChecked(True)
            else:
                self.rb_multi.setChecked(True)
            self.pdf_name_edit.setText(settings.pdf_name)

            self.preview_check.setChecked(settings.preview)
            self.cleanup_previous_check.setChecked(settings.cleanup_previous)
            if settings.preview_mode == "longest":
                self.rb_preview_longest.setChecked(True)
            elif settings.preview_mode == "custom":
                self.rb_preview_custom.setChecked(True)
            else:
                self.rb_preview_test.setChecked(True)
            self.preview_custom_edit.setText(settings.preview_custom)
            self.ask_before_move.setChecked(settings.ask_before_move)

            theme_button = {
                "dark": self.rb_dark,
                "light": self.rb_light,
                "system": self.rb_system,
            }.get(settings.theme, self.rb_dark)
            # Сигналы блокируются: применяем тему ниже одним вызовом.
            # Иначе при уже выбранной кнопке toggled не срабатывает и окно
            # остаётся в старой теме, пока диалоги получают новую.
            theme_button.blockSignals(True)
            theme_button.setChecked(True)
            theme_button.blockSignals(False)
            self.current_theme = self._resolve_theme(settings.theme)
            self._apply_theme(self.current_theme)

            self.language_combo.blockSignals(True)
            language_index = self.language_combo.findData(settings.language)
            self.language_combo.setCurrentIndex(max(0, language_index))
            self.language_combo.blockSignals(False)

            if settings.window_geometry:
                geometry = QByteArray.fromBase64(settings.window_geometry.encode("ascii"))
                if not geometry.isEmpty():
                    self.restoreGeometry(geometry)
            if settings.main_splitter_sizes:
                # Сохранённое соотношение важнее стартового 55:45.
                self._initial_splitter_pending = False
                self.main_splitter.setSizes(settings.main_splitter_sizes)
            if settings.splitter_sizes:
                self.names_splitter.setSizes(settings.splitter_sizes)

            self._on_auto_toggled()
            self._update_output_controls()
            self._update_generate_button()
        finally:
            self._loading_settings = False
        # После применения считаем интерфейс соответствующим сохранённому
        # состоянию: закрытие без изменений не должно ничего спрашивать.
        self._refresh_saved_snapshot()

    def _collect_settings(self) -> AppSettings:
        """Собирает AppSettings из текущего состояния интерфейса."""

        def geometry_text(obj) -> str:
            return bytes(obj.saveGeometry().toBase64()).decode("ascii")

        return AppSettings(
            template_path=self.template_path,
            font_path=self.font_path,
            selected_font_family=self.selected_font_family,
            selected_font_style=self.selected_font_style,
            font_size=self.font_size_spin.value(),
            text_color=tuple(self.text_color),
            letter_spacing=self.letter_spacing_spin.value(),
            x=self.x_edit.value(),
            y=self.y_edit.value(),
            x_auto=self.x_auto_check.isChecked(),
            y_auto=self.y_auto_check.isChecked(),
            x_offset=self.x_offset_spin.value(),
            y_offset=self.y_offset_spin.value(),
            line_spacing=self.line_spacing_spin.value(),
            margin=self.margin_spin.value(),
            safe_area_color=tuple(self.safe_area_color),
            marker_color=tuple(self.marker_color),
            align=self.get_align(),
            name_mode=self.get_name_mode(),
            split_after=self.split_after_spin.value(),
            output_dir=self.output_dir_edit.text().strip(),
            output_format=self.get_output_format(),
            pdf_mode=self.get_pdf_mode(),
            pdf_name=self.pdf_name_edit.text().strip(),
            preview=self.preview_check.isChecked(),
            preview_mode=self.get_preview_mode(),
            preview_custom=self.preview_custom_edit.text().strip(),
            theme=self.get_theme_choice(),
            language=str(self.language_combo.currentData() or language()),
            color_input_format=color_format(),
            ask_before_move=self.ask_before_move.isChecked(),
            cleanup_previous=self.cleanup_previous_check.isChecked(),
            window_geometry=geometry_text(self),
            splitter_sizes=self.names_splitter.sizes(),
            main_splitter_sizes=self.main_splitter.sizes(),
        )

    @staticmethod
    def _snapshot_key(settings: AppSettings) -> tuple:
        """Отпечаток значимых настроек: геометрия окна и сплиттеры не в счёт,
        чтобы обычное перемещение окна не считалось «изменением настроек»."""

        data = settings.to_dict()
        # color_input_format тоже исключён: пикер сохраняет его в файл сразу,
        # и смена формата не должна выглядеть как «изменённые настройки».
        for ignored in (
            "window_geometry",
            "splitter_sizes",
            "main_splitter_sizes",
            "color_input_format",
        ):
            data.pop(ignored, None)
        return tuple(sorted(data.items(), key=lambda item: str(item[0])))

    def _refresh_saved_snapshot(self) -> None:
        self._saved_snapshot = self._snapshot_key(self._collect_settings())

    def save_settings(self, *, silent: bool = False) -> bool:
        settings = self._collect_settings()
        try:
            self.settings_store.save(settings)
            self._refresh_saved_snapshot()
            if not silent:
                self.status_label.setText(tr("Настройки сохранены"))
            return True
        except OSError as exc:
            self._message("Ошибка сохранения", str(exc), [("ОК", "primary")])
            return False

    def reset_settings(self) -> None:
        """Возвращает настройки к значениям по умолчанию.

        Язык интерфейса и геометрия окна не сбрасываются: они к содержимому
        работы отношения не имеют.  Положение разделителей возвращается
        к состоянию первого открытия (55:45).
        """

        answer = self._message(
            "Сброс настроек",
            "Вернуть все настройки к значениям по умолчанию?",
            [
                (
                    "Сбросить",
                    "primary",
                    "Вернуть настройки по умолчанию. Язык интерфейса и размер "
                    "окна сохранятся.",
                ),
                ("Отмена", "", "Оставить текущие настройки без изменений."),
            ],
            default_btn=1,
        )
        if answer != 0:
            return
        current = self._collect_settings()
        defaults = AppSettings()
        defaults.window_geometry = current.window_geometry
        defaults.language = current.language
        try:
            self.settings_store.save(defaults)
        except OSError as exc:
            self._message("Ошибка сохранения", str(exc), [("ОК", "primary")])
            return
        self.apply_settings(defaults)
        # Соотношение колонок — как при первом открытии: предпросмотр 45%,
        # список ФИО свёрнут так же, как на старте.
        self._initial_splitter_pending = True
        self._apply_initial_splitter_ratio()
        self.names_splitter.setSizes([390, 0])
        self.status_label.setText(tr("Настройки сброшены"))

    def _on_language_changed(self, _index: int) -> None:
        selected = str(self.language_combo.currentData() or "ru")
        if selected == language():
            return
        answer = self._message(
            tr("Смена языка"),
            tr("Чтобы применить язык, приложение нужно перезапустить."),
            [(tr("Перезапустить сейчас"), "primary",
              tr("Сохранить настройки и сразу перезапустить приложение с новым языком.")),
             (tr("Позже"), "",
              tr("Применить язык при следующем запуске приложения."))],
        )
        if answer != 0:
            self.language_combo.blockSignals(True)
            index = self.language_combo.findData(language())
            self.language_combo.setCurrentIndex(max(0, index))
            self.language_combo.blockSignals(False)
            return
        if self.save_settings(silent=True):
            self._restarting = True
            self._restart_app()

    def _restart_app(self) -> None:
        if getattr(sys, "frozen", False):
            program = sys.executable
            arguments = sys.argv[1:]
        else:
            program = sys.executable
            arguments = [str(Path(sys.argv[0]).resolve()), *sys.argv[1:]]
        # Новый процесс задерживает показ окна: старый должен успеть
        # закрыться, чтобы окна не мелькали и не конфликтовали.
        # startDetached наследует окружение текущего процесса, поэтому
        # переменную выставляем прямо в os.environ.
        os.environ["AUTOFILL_RESTART_DELAY_MS"] = "900"
        # PySide6 возвращает из startDetached кортеж (успех, pid), а не bool.
        result = QProcess.startDetached(
            program,
            arguments,
            str(Path.cwd()),
        )
        if isinstance(result, tuple):
            started = bool(result[0]) if result else False
            pid = int(result[1]) if len(result) > 1 else 0
        else:
            started = bool(result)
            pid = 0
        log.info(
            "Перезапуск для смены языка: program=%s args=%s started=%s pid=%s",
            program,
            arguments,
            started,
            pid,
        )
        if not started:
            # Запасной путь: Qt мог не найти исполняемый файл, но subprocess
            # с отдельной группой процессов обычно срабатывает.
            try:
                process = subprocess.Popen(
                    [program, *arguments],
                    cwd=str(Path.cwd()),
                    env={**os.environ, "AUTOFILL_RESTART_DELAY_MS": "900"},
                    creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                    close_fds=True,
                )
                started = True
                log.info(
                    "Перезапуск через subprocess: pid=%s", process.pid
                )
            except OSError as exc:
                log.error("Не удалось перезапустить приложение: %s", exc)
        if not started:
            self._restarting = False
            self._message(
                "Смена языка",
                "Не удалось перезапустить приложение. Закройте и откройте его вручную.",
                [("ОК", "primary")],
            )
            return
        QApplication.quit()

    def closeEvent(self, event) -> None:
        # При смене языка настройки уже сохранены, а окно закрывается
        # программно: не показываем диалог «сохранить перед выходом».
        if self._restarting:
            event.accept()
            return
        if self._thread is not None and self._thread.isRunning():
            answer = self._message(
                "Генерация выполняется",
                "Генерация ещё не завершена. Отменить её и выйти?",
                [
                    (
                        "Отменить и выйти",
                        "",
                        "Остановить генерацию и закрыть приложение. "
                        "Незавершённые файлы не сохранятся.",
                    ),
                    (
                        "Не выходить",
                        "primary",
                        "Продолжить генерацию и остаться в приложении.",
                    ),
                ],
                default_btn=1,
            )
            if answer != 0:
                event.ignore()
                return
            if self._worker:
                self._worker.cancel()
            if self._thread:
                self._thread.quit()
                if not self._thread.wait(15000):
                    self._message(
                        "Генерация",
                        "Не удалось остановить генерацию за 15 секунд. Окно останется открытым.",
                        [("ОК", "primary")],
                    )
                    event.ignore()
                    return
            self._thread = None
            self._worker = None
            self._set_generating(False)

        # Если пользователь ничего не менял — сохраняем молча и выходим без
        # лишних вопросов.  Геометрия окна не считается изменением.
        if self._snapshot_key(self._collect_settings()) == self._saved_snapshot:
            self.save_settings(silent=True)
            event.accept()
            return

        answer = self._message(
            "Выход",
            "Настройки изменились. Сохранить их перед выходом?",
            [
                ("Сохранить", "primary", "Сохранить изменения настроек и выйти."),
                ("Не сохранять", "", "Выйти без сохранения изменений."),
                ("Отмена", "", "Вернуться в приложение."),
            ],
            default_btn=0,
        )
        if answer == 0:
            if not self.save_settings():
                event.ignore()
                return
            event.accept()
        elif answer == 1:
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Тема
    # ------------------------------------------------------------------
    def _resolve_theme(self, choice: str) -> str:
        if choice == "system":
            return "dark" if is_windows_theme() else "light"
        return "light" if choice == "light" else "dark"

    def get_theme_choice(self) -> str:
        if self.rb_system.isChecked():
            return "system"
        return "light" if self.rb_light.isChecked() else "dark"

    def change_theme(self, _checked: bool = False) -> None:
        if self._loading_settings:
            return
        # При переключении радиокнопок сначала приходит toggled(False) от
        # старой кнопки, когда ни одна ещё не выбрана. В этот момент тему
        # менять нельзя, иначе окно мигает и может остаться в чужой теме.
        if not any(button.isChecked() for button in self.theme_group.buttons()):
            return
        self._apply_theme(self._resolve_theme(self.get_theme_choice()))

    def _apply_theme(self, theme: str) -> None:
        theme = "light" if theme == "light" else "dark"
        self.current_theme = theme
        # apply_theme_tree дополнительно красит попапы комбобоксов и
        # автодополнения, которые findChildren не видит до первого показа.
        apply_theme_tree(self, theme)

        self._apply_title_bar_theme(self, theme)

    @staticmethod
    def _apply_title_bar_theme(window, theme: str) -> None:
        """Красит заголовок окна и повторяет попытку после показа.

        DWM иногда сбрасывает атрибуты, если применить их до появления
        нативного окна, поэтому обновляем их ещё раз через event loop.
        """

        apply_title_bar(window, theme)

    def apply_theme_to_dialog(self, dialog, theme: str | None = None) -> None:
        theme = theme or self.current_theme
        apply_theme_tree(dialog, theme)
        self._apply_title_bar_theme(dialog, theme)

    def apply_theme_to_completer(self, completer) -> None:
        style_popup(completer.popup(), self.current_theme)

    # ------------------------------------------------------------------
    # Источники и параметры
    # ------------------------------------------------------------------
    def _default_output_dir(self) -> str:
        location = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        base = Path(location) if location else Path.home() / "Documents"
        return str(base / "AutoFill")

    def choose_template(self) -> None:
        path = get_open_file_name(
            self,
            tr("Выберите шаблон грамоты"),
            self.template_path or str(Path.home()),
            tr("Изображения (*.jpg *.jpeg *.png)"),
        )
        if path:
            self._set_path_text(self.template_edit, path)

    def _on_template_changed(self, text: str) -> None:
        self.template_path = text.strip()
        self._template_cache = None
        self._schedule_preview()

    def choose_font_file(self) -> None:
        path = get_open_file_name(
            self,
            tr("Выберите файл шрифта"),
            self.font_path or str(Path.home()),
            tr("Шрифты (*.ttf *.otf *.ttc)"),
        )
        if path:
            self.font_path = path
            self.selected_font_family = ""
            self.font_edit.blockSignals(True)
            self._set_path_text(self.font_edit, path)
            self.font_edit.blockSignals(False)
            self.style_combo.clear()
            self.style_combo.setVisible(False)
            self._schedule_preview()

    def _set_color_preview(self, color: tuple[int, int, int, int]) -> None:
        self.color_preview.set_rgba(color)

    def _on_text_color_changed(self, color) -> None:
        self.text_color = clamp_rgba(color)
        self.color_preview.set_rgba(self.text_color)
        self._schedule_preview()

    def _on_font_text_changed(self, text: str) -> None:
        if self._loading_settings:
            return
        text = text.strip()
        if not text:
            self.font_path = ""
            self.selected_font_family = ""
            self.style_combo.clear()
            self.style_combo.setVisible(False)
            self._schedule_preview()
            return

        path = Path(text)
        if path.is_file() and path.suffix.lower() in {".ttf", ".otf", ".ttc"}:
            self.font_path = str(path)
            self.selected_font_family = ""
            self.style_combo.clear()
            self.style_combo.setVisible(False)
            self._schedule_preview()
            return

        family = next((name for name in self.fonts_data if name.casefold() == text.casefold()), None)
        if family:
            self.apply_font_family(family)
        else:
            # Пока введённое имя не совпало с реальным семейством, не
            # используем старый выбор шрифта неявно.
            self.selected_font_family = ""
            self.font_path = ""
            self.style_combo.blockSignals(True)
            self.style_combo.clear()
            self.style_combo.blockSignals(False)
            self.style_combo.setVisible(False)
        self._schedule_preview()

    def _on_style_changed(self, style: str) -> None:
        if style and self.selected_font_family:
            self.selected_font_style = style
        self._schedule_preview()

    def apply_font_path(self, path: str) -> None:
        path = str(path or "").strip()
        if not path or not Path(path).is_file():
            return
        target = Path(path).resolve()
        for family, styles in self.fonts_data.items():
            for style, candidate in styles.items():
                try:
                    matches = Path(candidate).resolve() == target
                except OSError:
                    matches = str(candidate) == path
                if matches:
                    self.font_edit.blockSignals(True)
                    self.font_edit.setText(family)
                    self.font_edit.blockSignals(False)
                    self.apply_font_family(family, preferred_style=style)
                    return

        self.font_path = path
        self.selected_font_family = ""
        self.selected_font_style = "Regular"
        self.font_edit.blockSignals(True)
        self._set_path_text(self.font_edit, path)
        self.font_edit.blockSignals(False)
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.blockSignals(False)
        self.style_combo.setVisible(False)
        self._schedule_preview()

    def apply_font_family(self, family: str, preferred_style: str | None = None) -> None:
        styles = self.fonts_data.get(family, {})
        if not styles:
            return
        self.selected_font_family = family
        self.font_path = ""
        sorted_styles = ordered_style_names(styles)
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItems(sorted_styles)
        preferred = preferred_style or self.selected_font_style
        if preferred in styles:
            self.selected_font_style = preferred
        else:
            self.selected_font_style = sorted_styles[0]
        self.style_combo.setCurrentText(self.selected_font_style)
        self.style_combo.setVisible(len(sorted_styles) > 1)
        self.style_combo.blockSignals(False)
        self._schedule_preview()

    def normalize_font_input(self) -> None:
        if self._loading_settings:
            return
        text = self.font_edit.text().strip()
        if not text:
            return
        if Path(text).is_file():
            return
        family = next((name for name in self.fonts_data if name.casefold() == text.casefold()), None)
        if family is None:
            prefix = text.casefold()
            matches = [name for name in self.fonts_data if name.casefold().startswith(prefix)]
            family = min(matches, key=len) if matches else None
        if family:
            self.font_edit.blockSignals(True)
            self.font_edit.setText(family)
            self.font_edit.blockSignals(False)
            self.apply_font_family(family)
        else:
            # Не позволяем старому выбору молча использоваться при генерации.
            self.font_path = ""
            self.selected_font_family = ""
            self.selected_font_style = "Regular"
            self.style_combo.clear()
            self.style_combo.setVisible(False)
            self.status_label.setText(
                tr("Шрифт «{name}» не найден").format(name=text)
            )
            self._schedule_preview()

    def _on_auto_toggled(self, _checked: bool = False) -> None:
        auto_x = self.x_auto_check.isChecked()
        auto_y = self.y_auto_check.isChecked()
        self.x_edit.setEnabled(not auto_x)
        self.y_edit.setEnabled(not auto_y)
        self._schedule_preview()

    def _set_name_mode(self, mode: str) -> None:
        for button in self.name_mode_group.buttons():
            if button.property("mode") == mode:
                button.setChecked(True)
                self._update_name_controls()
                return
        buttons = self.name_mode_group.buttons()
        if buttons:
            buttons[0].setChecked(True)
        self._update_name_controls()

    def _update_name_controls(self, _checked: bool = False) -> None:
        self.split_after_spin.setEnabled(self.get_name_mode() == "custom")

    def get_name_mode(self) -> str:
        for button in self.name_mode_group.buttons():
            if button.isChecked():
                return str(button.property("mode"))
        return "single_line"

    def get_align(self) -> str:
        if self.rb_center.isChecked():
            return "center"
        if self.rb_right.isChecked():
            return "right"
        return "left"

    def get_output_format(self) -> str:
        return "png" if self.rb_png.isChecked() else "pdf"

    def get_pdf_mode(self) -> str:
        return "multi" if self.rb_multi.isChecked() else "single"

    def get_preview_mode(self) -> str:
        if self.rb_preview_longest.isChecked():
            return "longest"
        if self.rb_preview_custom.isChecked():
            return "custom"
        return "test"

    def _update_output_controls(self, _checked: bool = False) -> None:
        is_pdf = self.rb_pdf.isChecked()
        is_single = self.rb_single.isChecked()
        self.rb_multi.setEnabled(is_pdf)
        self.rb_single.setEnabled(is_pdf)
        self.pdf_name_edit.setEnabled(is_pdf and is_single)
        self._schedule_preview()

    def _on_preview_custom_typed(self, _text: str) -> None:
        if not self.rb_preview_custom.isChecked():
            self.rb_preview_custom.setChecked(True)

    def choose_output_dir(self) -> None:
        path = get_existing_directory(
            self,
            tr("Выберите папку для сохранения"),
            self.output_dir_edit.text() or self._default_output_dir(),
        )
        if path:
            self._set_path_text(self.output_dir_edit, path)

    # ------------------------------------------------------------------
    # Шрифт и шаблон
    # ------------------------------------------------------------------
    def get_font_path(self) -> str:
        if self.font_path and Path(self.font_path).is_file():
            return self.font_path
        if self.selected_font_family:
            path = resolve_font_path(self.fonts_data, self.selected_font_family, self.selected_font_style)
            if path:
                return path
        text = self.font_edit.text().strip()
        if text and Path(text).is_file() and Path(text).suffix.lower() in {".ttf", ".otf", ".ttc"}:
            self.font_path = text
            self.selected_font_family = ""
            return text
        if text:
            path = resolve_font_path(self.fonts_data, text, self.selected_font_style)
            if path:
                return path
        raise ValueError("Шрифт не выбран или файл шрифта не найден.")

    def get_font(self) -> ImageFont.FreeTypeFont:
        path = self.get_font_path()
        size = self.font_size_spin.value()
        key = (path, size)
        font = self._font_cache.get(key)
        if font is None:
            try:
                font = ImageFont.truetype(path, size=size)
            except Exception as exc:
                raise ValueError(f"Не удалось загрузить шрифт «{Path(path).name}»: {exc}") from exc
            if len(self._font_cache) > 24:
                self._font_cache.clear()
            self._font_cache[key] = font
        return font

    def _get_template(self):
        if not self.template_path or not Path(self.template_path).is_file():
            raise ValueError("Выберите существующий шаблон грамоты.")
        stat = Path(self.template_path).stat()
        key = (str(Path(self.template_path).resolve()), stat.st_mtime_ns, stat.st_size)
        if self._template_cache is not None and self._template_cache[0] == key:
            return self._template_cache[1], self._template_cache[2]
        template, dpi = load_template(self.template_path)
        self._template_cache = (key, template, dpi)
        return template, dpi

    def get_render_config(self) -> RenderConfig:
        return RenderConfig(
            font_path=self.get_font_path(),
            font_size=self.font_size_spin.value(),
            text_color=tuple(self.text_color),
            x="center" if self.x_auto_check.isChecked() else self.x_edit.value(),
            y="center" if self.y_auto_check.isChecked() else self.y_edit.value(),
            x_offset=self.x_offset_spin.value(),
            y_offset=self.y_offset_spin.value(),
            align=self.get_align(),
            line_spacing=self.line_spacing_spin.value(),
            letter_spacing=self.letter_spacing_spin.value(),
            margin=self.margin_spin.value(),
            name_mode=self.get_name_mode(),
            split_after=self.split_after_spin.value(),
        )

    def get_names_list(self) -> list[list[str]]:
        return self.names_editor.people()

    def is_person_in_list(self, person_parts: list[str], people_list: list[list[str]]) -> bool:
        key = " ".join(person_parts).casefold()
        return any(" ".join(item).casefold() == key for item in people_list)

    # ------------------------------------------------------------------
    # Предпросмотр
    # ------------------------------------------------------------------
    def _schedule_preview(self) -> None:
        if not self._loading_settings and not self._is_generating():
            self._preview_timer.start()

    def _connect_preview_signals(self) -> None:
        self.font_size_spin.valueChanged.connect(self._schedule_preview)
        self.letter_spacing_spin.valueChanged.connect(self._schedule_preview)
        self.x_edit.valueChanged.connect(self._schedule_preview)
        self.y_edit.valueChanged.connect(self._schedule_preview)
        self.x_offset_spin.valueChanged.connect(self._schedule_preview)
        self.y_offset_spin.valueChanged.connect(self._schedule_preview)
        self.line_spacing_spin.valueChanged.connect(self._schedule_preview)
        self.split_after_spin.valueChanged.connect(self._schedule_preview)
        self.margin_spin.valueChanged.connect(self._schedule_preview)
        for button in self.align_group.buttons():
            button.toggled.connect(self._schedule_preview)
        for button in self.name_mode_group.buttons():
            button.toggled.connect(self._schedule_preview)
            button.toggled.connect(self._update_name_controls)
        for button in self.preview_group.buttons():
            button.toggled.connect(self._schedule_preview)
        self.preview_custom_edit.textEdited.connect(self._on_preview_custom_typed)
        self.preview_custom_edit.textChanged.connect(self._schedule_preview)
        self.names_editor.changed.connect(self._schedule_preview)
        self.style_combo.currentTextChanged.connect(self._schedule_preview)
        for button in (self.rb_png, self.rb_pdf, self.rb_multi, self.rb_single):
            button.toggled.connect(self._schedule_preview)

        # Системная тема может меняться на лету.
        with suppress(AttributeError, TypeError):
            QApplication.instance().styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)

    def _on_system_theme_changed(self, _scheme=None) -> None:
        if self.rb_system.isChecked():
            self._apply_theme(self._resolve_theme("system"))

    def _on_names_changed(self) -> None:
        self._update_generate_button()

    def _on_excluded_count_changed(self, count: int) -> None:
        count = max(0, int(count))
        self.excluded_section.set_title(f"Исключения ({count})" if count else "Исключения")
        if not count:
            self.excluded_section.setVisible(False)
            self.names_splitter.setSizes([1, 0])
            return
        if not self.excluded_section.isHidden():
            return
        self.excluded_section.set_expanded(True)
        self.excluded_section.setVisible(True)
        total = sum(self.names_splitter.sizes()) or self.names_splitter.height() or 600
        self.names_splitter.setSizes([max(300, total - 220), 220])

    def _update_generate_button(self) -> None:
        count = self.names_editor.count()
        generating = self._is_generating()
        if count:
            if is_english():
                label = tr("Сгенерировать {count} грамот").format(count=count)
            else:
                label = (
                    f"Сгенерировать {count} "
                    f"{plural(count, ('грамоту', 'грамоты', 'грамот'))}"
                )
            self.generate_btn.setText(label)
        else:
            self.generate_btn.setText(tr("Сгенерировать грамоты"))
        self.generate_btn.setEnabled(count > 0 and not generating)
        self.generate_btn.setToolTip(
            "" if count else tr("Добавьте хотя бы одно ФИО")
        )
        if hasattr(self, "action_generate"):
            self.action_generate.setEnabled(count > 0 and not generating)
        self.preview_pane.open_button.setEnabled(count > 0 and not generating)

    def get_preview_parts(self, people: list[list[str]]) -> list[str]:
        mode = self.get_preview_mode()
        if mode == "longest" and people:
            return max(people, key=lambda item: sum(len(word) for word in item))
        if mode == "custom":
            text = self.preview_custom_edit.text().strip()
            if text:
                return text.split()
        return ["Иванов", "Иван", "Иванович"]

    def _make_preview_image(self, people: list[list[str]] | None = None, *, allow_empty: bool = False):
        if not self.template_path or not Path(self.template_path).is_file():
            raise ValueError("Выберите шаблон грамоты.")
        template, _dpi = self._get_template()
        font = self.get_font()
        people = people if people is not None else self.get_names_list()
        if not people:
            if not allow_empty:
                raise ValueError("Добавьте список ФИО.")
            people = [["Иванов", "Иван", "Иванович"]]
        parts = self.get_preview_parts(people)
        config = self.get_render_config()
        return render_page(template, parts, font, config)

    def update_live_preview(self) -> None:
        if self._is_generating():
            return
        if not self.template_path or not Path(self.template_path).is_file():
            self.preview_pane.set_message(tr("Выберите шаблон грамоты"))
            return
        try:
            self.get_font_path()
        except ValueError:
            self.preview_pane.set_message(tr("Выберите шрифт"))
            return
        try:
            image = self._make_preview_image(allow_empty=True)
        except Exception as exc:
            log.debug("Живой предпросмотр недоступен: %s", exc)
            self.preview_pane.set_message(str(exc))
            return
        self.preview_pane.set_image(image)

    def make_preview(self, people: list[list[str]] | None = None) -> bool:
        try:
            image = self._make_preview_image(people)
        except Exception as exc:
            self._message("Ошибка предпросмотра", str(exc), [("ОК", "primary")])
            return False
        self.preview_image = image
        self.status_label.setText(tr("Предпросмотр создан"))
        return True

    def _open_editor(self, people=None, *, ok_text: str = "Применить") -> int:
        if not self.template_path or not Path(self.template_path).is_file():
            self._message("Ошибка", "Сначала выберите шаблон грамоты.", [("ОК", "primary")])
            return int(QDialog.Rejected)
        initial_x = None if self.x_auto_check.isChecked() else self.x_edit.value()
        initial_y = None if self.y_auto_check.isChecked() else self.y_edit.value()
        try:
            render_config = self.get_render_config()
        except ValueError:
            render_config = None
        preview_people = people if people is not None else self.get_names_list()
        preview_parts = self.get_preview_parts(preview_people)
        try:
            dialog = PointPickerDialog(
                self.template_path,
                self,
                initial_x,
                initial_y,
                self.get_align(),
                render_config=render_config,
                preview_parts=preview_parts,
                safe_margin=self.margin_spin.value(),
                auto_x=self.x_auto_check.isChecked(),
                auto_y=self.y_auto_check.isChecked(),
                safe_area_color=self.safe_area_color,
                marker_color=self.marker_color,
                fonts_data=self.fonts_data,
            )
        except Exception as exc:
            self._error(f"Не удалось открыть шаблон: {exc}")
            return int(QDialog.Rejected)
        if hasattr(dialog, "ok_btn"):
            dialog.ok_btn.setText(ok_text)
        self.apply_theme_to_dialog(dialog, self.current_theme)
        result = int(dialog.exec())
        if result == int(QDialog.Accepted):
            self._apply_editor_values(dialog)
        return result

    def _apply_editor_values(self, dialog) -> None:
        x, y = dialog.get_point()
        align = dialog.get_align()
        align_button = {
            "left": self.rb_left,
            "center": self.rb_center,
            "right": self.rb_right,
        }.get(align)
        if align_button is not None:
            align_button.setChecked(True)

        if hasattr(dialog, "get_auto_x") and hasattr(dialog, "get_auto_y"):
            self.x_auto_check.setChecked(dialog.get_auto_x())
            self.y_auto_check.setChecked(dialog.get_auto_y())
        elif getattr(dialog, "point_changed", True):
            # Старые/тестовые диалоги без галочек автоцентра.
            self.x_auto_check.setChecked(False)
            self.y_auto_check.setChecked(False)
        self.x_edit.setValue(max(0, x))
        self.y_edit.setValue(max(0, y))

        has_style = getattr(dialog, "render_config", None) is not None
        if has_style and hasattr(dialog, "get_font_path"):
            font_path = dialog.get_font_path()
            if font_path:
                self.apply_font_path(font_path)
        if has_style and hasattr(dialog, "get_font_size"):
            self.font_size_spin.setValue(dialog.get_font_size())
        if has_style and hasattr(dialog, "get_text_color"):
            self.text_color = tuple(dialog.get_text_color())
            self._set_color_preview(self.text_color)
        if has_style and hasattr(dialog, "get_letter_spacing"):
            self.letter_spacing_spin.setValue(dialog.get_letter_spacing())
        if hasattr(dialog, "get_margin"):
            self.margin_spin.setValue(dialog.get_margin())
        if hasattr(dialog, "get_safe_area_color"):
            self.safe_area_color = tuple(dialog.get_safe_area_color())
        if hasattr(dialog, "get_marker_color"):
            self.marker_color = tuple(dialog.get_marker_color())
        # Цвета крестика и линии полей должны переживать закрытие приложения,
        # даже если пользователь потом выйдет без отдельного сохранения.
        self.save_settings(silent=True)
        self._schedule_preview()

    def show_preview_dialog(self, people=None) -> int:
        return self._open_editor(people=people, ok_text="Продолжить")

    def open_preview(self) -> None:
        if not self.get_names_list():
            self._message("Редактор", "Добавьте хотя бы одно ФИО.", [("ОК", "primary")])
            return
        self._open_editor(ok_text="Применить")

    def pick_position(self) -> None:
        self._open_editor(ok_text="Применить")

    def reset_position(self) -> None:
        self.x_auto_check.setChecked(True)
        self.y_auto_check.setChecked(True)
        self.x_edit.setValue(0)
        self.y_edit.setValue(0)
        self.x_offset_spin.setValue(0)
        self.y_offset_spin.setValue(0)
        self.line_spacing_spin.setValue(0)
        self.rb_left.setChecked(True)
        self._schedule_preview()

    # ------------------------------------------------------------------
    # Списки
    # ------------------------------------------------------------------
    def load_names_file(self) -> None:
        path = get_open_file_name(
            self,
            tr("Выберите файл со списком"),
            str(Path.home()),
            tr("Текст (*.txt *.csv);;Все файлы (*)"),
        )
        if not path:
            return
        try:
            new_content = read_text_file(path).replace("\r\n", "\n").replace("\r", "\n").strip()
        except (OSError, UnicodeError) as exc:
            self._message("Ошибка чтения", str(exc), [("ОК", "primary")])
            return
        if not new_content:
            self._message("Загрузка списка", "Файл пуст.", [("ОК", "primary")])
            return

        if self.names_editor.count():
            answer = self._message(
                "Загрузка списка",
                "Текущий список не пуст. Что сделать?",
                [
                    ("Заменить", "primary",
                     "Заменить текущий список содержимым выбранного файла."),
                    ("Добавить в конец", "",
                     "Добавить строки из файла в конец текущего списка."),
                    ("Отмена", "", "Не загружать файл и оставить список как есть."),
                ],
            )
            if answer == 0:
                self.names_editor.set_text(new_content)
            elif answer == 1:
                self.names_editor.append(new_content)
            else:
                return
        else:
            self.names_editor.set_text(new_content)
        self.names_editor.search_edit.clear()
        self.status_label.setText(
            tr("Загружен список: {name}").format(name=Path(path).name)
        )

    def move_excluded_to_main(self) -> None:
        excluded = self.excluded_editor.people()
        if not excluded:
            return
        # Снимаем фильтр, иначе добавленные строки останутся скрытыми.
        self.names_editor.search_edit.clear()
        current = self.names_editor.people()
        if self.ask_before_move.isChecked():
            answer = self._message(
                "Перенос исключений",
                "Как перенести исключения в основной список?",
                [
                    (
                        "Добавить отсутствующие",
                        "primary",
                        "Добавить в основной список только те ФИО, которых там "
                        "ещё нет.",
                    ),
                    (
                        "Заменить основной список",
                        "",
                        "Очистить основной список и заполнить его исключениями.",
                    ),
                    ("Отмена", "", "Оставить оба списка без изменений."),
                ],
            )
            if answer == 0:
                missing = [parts for parts in excluded if not self.is_person_in_list(parts, current)]
                if missing:
                    self.names_editor.append("\n".join(" ".join(parts) for parts in missing))
                self.excluded_editor.clear()
                self.status_label.setText(tr("Исключения перенесены"))
                return
            if answer == 1:
                self.names_editor.set_text("\n".join(" ".join(parts) for parts in excluded))
                self.excluded_editor.clear()
                self.status_label.setText(
                    tr("Основной список заменён исключениями")
                )
                return
            return

        missing = [parts for parts in excluded if not self.is_person_in_list(parts, current)]
        if missing:
            self.names_editor.append("\n".join(" ".join(parts) for parts in missing))
        self.excluded_editor.clear()

    def _merge_excluded(self, people: list[list[str]]) -> None:
        existing = self.excluded_editor.people()
        keys = {" ".join(item).casefold() for item in existing}
        for parts in people:
            key = " ".join(parts).casefold()
            if key not in keys:
                existing.append(parts)
                keys.add(key)
        self.excluded_editor.set_text("\n".join(" ".join(parts) for parts in existing))
        self.excluded_editor.search_edit.clear()

    # ------------------------------------------------------------------
    # Генерация
    # ------------------------------------------------------------------
    def _validate_before_generation(self) -> bool:
        if not self.template_path or not Path(self.template_path).is_file():
            return self._error("Выберите существующий шаблон грамоты.")
        if not self.get_names_list():
            return self._error("Добавьте список ФИО.")
        if self.font_size_spin.value() <= 0:
            return self._error("Укажите положительный размер шрифта.")
        try:
            self.get_font_path()
        except ValueError as exc:
            return self._error(str(exc))
        return True

    def _collect_lines(self, people: list[list[str]], font, img_width: int) -> dict[tuple[str, ...], list[str]]:
        config = self.get_render_config()
        result: dict[tuple[str, ...], list[str]] = {}
        for parts in people:
            lines = format_name_lines(parts, config.name_mode, config.split_after)
            if lines is None:
                lines = resolve_auto_lines(
                    parts,
                    font,
                    config.letter_spacing,
                    img_width,
                    config.margin,
                )
            result[tuple(parts)] = lines
        return result

    def _find_problematic(self, people: list[list[str]], font, img_width: int, img_height: int):
        config = self.get_render_config()
        lines_by_key = self._collect_lines(people, font, img_width)
        problematic = []
        for parts in people:
            lines = lines_by_key[tuple(parts)]
            problems = check_text_bounds(
                lines,
                font,
                config.x,
                config.align,
                config.letter_spacing,
                img_width,
                config.margin,
                img_height=img_height,
                y=config.y,
                x_offset=config.x_offset,
                y_offset=config.y_offset,
                line_spacing=config.line_spacing,
            )
            if problems:
                problematic.append((parts, problems))
        return problematic, lines_by_key

    def _existing_output_count(self, people: list[list[str]], output_dir: Path, fmt: str) -> int:
        suffix = ".png" if fmt == "png" else ".pdf"
        seen: dict[str, Path] = {}
        for parts in people:
            path = output_dir / f"{safe_stem_from_parts(parts)}{suffix}"
            seen.setdefault(path.name.casefold(), path)
        return sum(1 for path in seen.values() if path.exists())

    def generate_all(self) -> None:
        if self._is_generating():
            return
        if not self._validate_before_generation():
            return

        try:
            template, _dpi = self._get_template()
            font = self.get_font()
            output_dir = ensure_output_dir(self.output_dir_edit.text().strip() or self._default_output_dir())
        except Exception as exc:
            self._error(str(exc))
            return
        self._set_path_text(self.output_dir_edit, str(output_dir))

        people = self.get_names_list()
        seen: set[str] = set()
        duplicates: list[list[str]] = []
        unique: list[list[str]] = []
        for parts in people:
            key = " ".join(parts).casefold()
            if key in seen:
                duplicates.append(parts)
            else:
                seen.add(key)
                unique.append(parts)

        if duplicates:
            message = tr("Найдены дубликаты ({count}):\n\n").format(
                count=len(duplicates)
            )
            message += "\n".join(f"• {' '.join(parts)}" for parts in duplicates[:12])
            if len(duplicates) > 12:
                message += "\n" + tr("…и ещё {count}").format(
                    count=len(duplicates) - 12
                )
            answer = self._message(
                "Дубликаты в списке",
                message,
                [
                    (
                        "Продолжить",
                        "primary",
                        "Оставить дубликаты и сгенерировать грамоты для всех "
                        "строк списка.",
                    ),
                    (
                        "Удалить дубликаты",
                        "",
                        "Оставить по одному экземпляру каждого ФИО и продолжить.",
                    ),
                    ("Отмена", "", "Не генерировать грамоты."),
                ],
            )
            if answer == 1:
                people = unique
                self.names_editor.set_text("\n".join(" ".join(parts) for parts in people))
            elif answer != 0:
                self.status_label.setText(tr("Отменено пользователем"))
                return

        try:
            font = self.get_font()
            img_width, img_height = template.size
            problematic, _lines = self._find_problematic(people, font, img_width, img_height)
        except Exception as exc:
            self._error(str(exc))
            return

        generated_people = people
        if problematic:
            message = tr("Текст выходит за поля для печати у {count} грамот:\n\n").format(
                count=len(problematic)
            )
            for parts, problems in problematic[:12]:
                details = "; ".join(
                    tr("{text}: +{overflow}px ({side})").format(
                        text=text or tr("блок"),
                        overflow=overflow,
                        side=side,
                    )
                    for text, overflow, side in problems
                )
                message += f"• {' '.join(parts)}: {details}\n"
            if len(problematic) > 12:
                message += "\n" + tr("…и ещё {count}").format(
                    count=len(problematic) - 12
                )
            answer = self._message(
                "Текст выходит за поля для печати",
                message,
                [
                    (
                        "Сделать все",
                        "primary",
                        "Сгенерировать все грамоты, даже если текст выходит за "
                        "поля для печати.",
                    ),
                    (
                        "Только корректные",
                        "",
                        "Пропустить проблемные ФИО и перенести их в исключения.",
                    ),
                    ("Отмена", "", "Не генерировать грамоты."),
                ],
            )
            if answer == 1:
                bad_keys = {tuple(parts) for parts, _ in problematic}
                generated_people = [parts for parts in people if tuple(parts) not in bad_keys]
                self._merge_excluded([parts for parts, _ in problematic])
                if not generated_people:
                    self._error("Нет ни одной грамоты, которая помещается в поля для печати.")
                    return
            elif answer != 0:
                self.status_label.setText(tr("Отменено пользователем"))
                return

        if self.preview_check.isChecked():
            result = self.show_preview_dialog(generated_people)
            if result == QDialog.Rejected:
                self.status_label.setText(tr("Отменено пользователем"))
                return

        policy = "number"
        fmt = self.get_output_format()
        if fmt == "pdf" and self.get_pdf_mode() == "single":
            stem = safe_pdf_stem(self.pdf_name_edit.text())
            target = output_dir / f"{stem}.pdf"
            if target.exists():
                answer = self._message(
                    "Файл уже существует",
                    tr("Файл «{name}» уже существует. Что сделать?").format(
                        name=target.name
                    ),
                    [
                        ("Заменить", "primary", "Перезаписать файл новой грамотой."),
                        (
                            "Создать с номером",
                            "",
                            "Сохранить существующий файл, а новую грамоту записать "
                            "рядом с суффиксом номера.",
                        ),
                        (
                            "Оставить существующий",
                            "",
                            "Не трогать файл: грамота для него не создаётся.",
                        ),
                        ("Отмена", "", "Не генерировать грамоты."),
                    ],
                )
                if answer == 0:
                    policy = "replace"
                elif answer == 1:
                    policy = "number"
                elif answer == 2:
                    policy = "skip"
                else:
                    self.status_label.setText(tr("Отменено пользователем"))
                    return
            else:
                policy = "replace"
        else:
            existing = self._existing_output_count(generated_people, output_dir, fmt)
            if existing:
                answer = self._message(
                    "Файлы уже существуют",
                    tr(
                        "В папке уже есть {count} файл(ов) с такими именами.\n"
                        "Что сделать со всеми?\n\n"
                        "«Оставить существующие»: старые файлы не пересоздаются, "
                        "остальные ФИО будут сгенерированы."
                    ).format(count=existing),
                    [
                        (
                            "Заменить все",
                            "primary",
                            "Перезаписать существующие файлы новыми грамотами.",
                        ),
                        (
                            "Создать с номерами",
                            "",
                            "Оставить старые файлы, а новые сохранить рядом с "
                            "суффиксом номера.",
                        ),
                        (
                            "Оставить существующие",
                            "",
                            "Пропустить ФИО, для которых файл уже есть; остальные "
                            "грамоты будут созданы.",
                        ),
                        ("Отмена", "", "Не генерировать грамоты."),
                    ],
                )
                if answer == 0:
                    policy = "replace"
                elif answer == 1:
                    policy = "number"
                elif answer == 2:
                    policy = "skip"
                else:
                    self.status_label.setText(tr("Отменено пользователем"))
                    return

        # Очистка выполняется только после всех подтверждений, чтобы отмена
        # предпросмотра или выбора конфликта не удаляла старые файлы.
        if self.cleanup_previous_check.isChecked():
            managed = load_manifest(output_dir)
            try:
                template_resolved = Path(self.template_path).resolve()
                managed = [
                    item for item in managed
                    if (output_dir / item).resolve() != template_resolved
                ]
            except OSError:
                pass
            if managed:
                answer = self._message(
                    "Очистка предыдущих файлов",
                    tr(
                        "Удалить {count} файл(ов), созданных AutoFill ранее?\n"
                        "Чужие файлы и папки не затрагиваются."
                    ).format(count=len(managed)),
                    [
                        (
                            "Удалить",
                            "",
                            "Удалить только файлы из манифеста AutoFill. Шаблон, "
                            "чужие файлы и папки не затрагиваются.",
                        ),
                        (
                            "Отмена",
                            "primary",
                            "Не удалять файлы и продолжить генерацию без очистки.",
                        ),
                    ],
                    default_btn=1,
                )
                if answer != 0:
                    self.status_label.setText(tr("Отменено пользователем"))
                    return
                removed, errors = cleanup_manifest(output_dir, exclude=self.template_path)
                if errors:
                    self._message("Очистка", "\n".join(errors[:15]), [("ОК", "primary")])
                self.status_label.setText(
                    tr("Удалено ранее созданных файлов: {removed}").format(
                        removed=removed
                    )
                )
            self.cleanup_previous_check.setChecked(False)

        try:
            render_config = self.get_render_config()
            output_config = OutputConfig(
                output_dir=str(output_dir),
                output_format=fmt,
                pdf_mode=self.get_pdf_mode(),
                pdf_name=self.pdf_name_edit.text().strip() or "Все_грамоты",
                conflict_policy=policy,
                cleanup_previous=False,
            )
            job = GenerationJob(
                template_path=str(self.template_path),
                people=tuple(tuple(parts) for parts in generated_people),
                render=render_config,
                output=output_config,
            )
        except Exception as exc:
            self._error(str(exc))
            return
        self._start_generation(job)

    def _start_generation(self, job: GenerationJob) -> None:
        self._thread = QThread(self)
        self._worker = GenerationWorker(job)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_generation_progress)
        self._worker.finished.connect(self._on_generation_finished)
        self._worker.failed.connect(self._on_generation_failed)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._worker.deleteLater)
        self._set_generating(True)
        self.progress_bar.setRange(0, len(job.people))
        self.progress_bar.setValue(0)
        self.status_label.setText(tr("Генерация…"))
        self._thread.start()

    def _set_generating(self, active: bool) -> None:
        self.tabs.setEnabled(not active)
        self.generate_btn.setEnabled(not active)
        self.action_generate.setEnabled(not active)
        self.action_preview.setEnabled(not active)
        self.cancel_btn.setVisible(active)
        self.progress_bar.setVisible(active)
        self.open_dir_btn.setEnabled(not active)
        self.preview_pane.setEnabled(not active)
        if not active:
            self.cancel_btn.setEnabled(True)

    def _on_generation_progress(self, done: int, total: int, name: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(min(done, total))
        if name:
            self.status_label.setText(
                tr("Генерация: {done}/{total}, {name}").format(
                    done=done, total=total, name=name
                )
            )
        else:
            self.status_label.setText(
                tr("Генерация: {done}/{total}").format(done=done, total=total)
            )

    def _stop_worker_thread(self) -> None:
        thread = self._thread
        if thread is not None:
            thread.quit()
            if thread.isRunning():
                thread.wait(15000)
            thread.deleteLater()
        self._thread = None
        self._worker = None

    def _on_generation_finished(self, result) -> None:
        self._stop_worker_thread()
        self._set_generating(False)
        self.generate_btn.setEnabled(True)
        self._update_generate_button()

        if getattr(result, "cancelled", False):
            self.status_label.setText(tr("Генерация отменена"))
            self._message("Генерация", "Генерация отменена.", [("ОК", "primary")])
            self._schedule_preview()
            return

        output_dir = getattr(result, "output_dir", self.output_dir_edit.text())
        self.open_dir_btn.setVisible(True)
        if is_english():
            word = "diploma" if result.created == 1 else "diplomas"
        else:
            word = plural(result.created, ("грамота", "грамоты", "грамот"))
        self.status_label.setText(
            tr("Готово: {created} {word} ({output_dir})").format(
                created=result.created, word=word, output_dir=output_dir
            )
        )

        created_word = (
            "diploma" if result.created == 1 else "diplomas"
        ) if is_english() else plural(
            result.created, ("грамота", "грамоты", "грамот")
        )
        lines = [
            tr("Создано: {created} {word}").format(
                created=result.created, word=created_word
            ),
            tr("Пропущено: {count}").format(count=result.skipped),
        ]
        if result.errors:
            lines.append(tr("Ошибок: {count}").format(count=len(result.errors)))
            lines.append("")
            for name, error in result.errors[:10]:
                lines.append(f"• {name}: {error}")
            if len(result.errors) > 10:
                lines.append(
                    tr("…и ещё {count}").format(count=len(result.errors) - 10)
                )
        if result.files:
            lines.append("")
            lines.append(tr("Файлов создано: {count}").format(count=len(result.files)))
            if len(result.files) == 1:
                lines.append(Path(result.files[0]).name)
        lines.append("")
        lines.append(tr("Папка: {path}").format(path=output_dir))

        answer = self._message(
            "Готово",
            "\n".join(lines),
            [
                (
                    "Открыть папку",
                    "primary",
                    "Открыть папку с созданными файлами в проводнике.",
                ),
                ("Закрыть", "", "Закрыть окно и вернуться к настройкам."),
            ],
        )
        if answer == 0:
            self.open_output_dir()
        self._schedule_preview()

    def _on_generation_failed(self, details: str) -> None:
        self._stop_worker_thread()
        self._set_generating(False)
        self._update_generate_button()
        self.status_label.setText(tr("Ошибка генерации"))
        self._message("Ошибка генерации", details, [("ОК", "primary")])
        self._schedule_preview()

    def cancel_generation(self) -> None:
        if self._worker:
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.status_label.setText(tr("Отмена…"))

    def _is_generating(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    # ------------------------------------------------------------------
    # Вспомогательные диалоги
    # ------------------------------------------------------------------
    def _message(
        self,
        title: str,
        text: str,
        buttons: list[tuple[str, str] | tuple[str, str, str]] | None = None,
        default_btn: int = 0,
    ) -> int | None:
        specs: list[tuple[str, str, str]] = []
        for spec in buttons or []:
            label, kind = spec[0], spec[1]
            tooltip = tr(spec[2]) if len(spec) > 2 and spec[2] else ""
            if not tooltip:
                # У каждой кнопки диалога должно быть описание, даже у «ОК».
                close_labels = {"ОК", "OK", "Закрыть"}
                tooltip = tr(
                    "Закрыть окно."
                    if label in close_labels
                    else "Подтвердить выбор и закрыть окно."
                )
            specs.append((tr(label), kind, tooltip))
        dialog = MessageDialog(
            self,
            tr(title),
            tr(text),
            buttons=specs or None,
            default_btn=default_btn,
        )
        self.apply_theme_to_dialog(dialog, self.current_theme)
        dialog.exec()
        return dialog.clicked_index

    def _error(self, text: str) -> bool:
        self._message("Ошибка", text, [("ОК", "primary")])
        return False

    def open_output_dir(self) -> None:
        try:
            path = ensure_output_dir(self.output_dir_edit.text().strip() or self._default_output_dir())
        except Exception as exc:
            self._error(str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ------------------------------------------------------------------
    # Справка
    # ------------------------------------------------------------------
    def show_help(self) -> None:
        sections = [
            tr("КАК РАБОТАТЬ"),
            tr(
                "1. Выберите шаблон грамоты (JPG или PNG).\n"
                "2. Выберите шрифт из списка или укажите файл TTF, OTF или TTC.\n"
                "3. Настройте размер, цвет и интервал текста.\n"
                "4. Вставьте список ФИО: каждая строка соответствует одному человеку.\n"
                "5. Откройте вкладку «Позиция» и настройте место текста. Можно открыть\n"
                "   редактор и указать точку прямо на шаблоне.\n"
                "6. Нажмите «Сгенерировать»."
            ),
            tr("РЕДАКТОР"),
            tr(
                "Справа показан живой предпросмотр. Двойной клик по нему или клавиша F5\n"
                "открывает редактор. В редакторе можно изменить шрифт, размер, цвет,\n"
                "положение, выравнивание и поля для печати. Перед генерацией редактор\n"
                "можно открывать автоматически."
            ),
            tr("ПОИСК"),
            tr(
                "Поиск показывает только подходящие строки. Пока поиск включён, список\n"
                "нельзя редактировать, чтобы не потерять скрытые строки. Очистите поиск,\n"
                "чтобы вернуться к редактированию."
            ),
            tr("ИСКЛЮЧЕНИЯ"),
            tr(
                "Сюда попадают ФИО, которые не помещаются в поля для печати. Их можно\n"
                "вернуть в основной список. Перед переносом приложение спросит подтверждение."
            ),
            tr("ФАЙЛЫ"),
            tr(
                "AutoFill не удаляет всю папку. Он убирает только свои старые файлы,\n"
                "которые создал сам (по манифесту .autofill-manifest.json). Если файл\n"
                "с таким именем уже есть, выберите: заменить, добавить номер или\n"
                "оставить существующие (старые файлы не пересоздаются, остальные\n"
                "грамоты будут созданы). Решение применяется ко всей пачке."
            ),
            tr("ГОРЯЧИЕ КЛАВИШИ"),
            tr(
                "Ctrl+O: шаблон\n"
                "Ctrl+Shift+O: список\n"
                "Ctrl+G: генерация\n"
                "F5: редактор\n"
                "Esc: отмена генерации"
            ),
            tr("Настройки сохраняются при выходе или кнопкой в разделе «Настройки»."),
        ]
        self._message("Инструкция", "\n\n".join(sections), [("Понятно", "primary")])

    def show_license(self) -> None:
        text = """AutoFill

Required Notice: Copyright (c) 2026 TWorker and Maxim Odincov. All rights reserved.

Polyform Noncommercial License 1.0.0
https://polyformproject.org/licenses/noncommercial/1.0.0"""
        self._message("Лицензия", text, [("Закрыть", "primary")])

    def show_about(self) -> None:
        text = f"""AutoFill {__version__}

{tr("Массовое заполнение грамот ФИО.")}

{tr("Авторы:")}
Alexey «TWorker» Zhaliy
Maxim «jojer» Odincov

Polyform Noncommercial License 1.0.0"""
        self._message("О программе", text, [("Закрыть", "primary")])
