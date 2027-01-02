# -*- coding: utf-8 -*-
"""Tabbed touch-friendly FastbarSettingsDialog and headless controller.

Routes config writes through ``src/config.py:save_config(...)`` with immutable
revision checking and single-use confirmation for readable protected replacement.
Zero drag-and-drop; ``>= 44 pt`` rows/controls for touch ergonomics and bounded
phone-width layouts (``375-430 pt``) with zero horizontal overflow.
"""

from __future__ import annotations

import copy
import json
import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

from .config import (
    ACTION_SPECS,
    GROUP_IDS,
    GROUP_SPECS,
    LEGACY_PACKAGE_ID,
    META_OK_DICT,
    ConfigClassification,
    MetaRevision,
    ProfileName,
    ProtectionTier,
    ReplaceConfirmation,
    SaveResult,
    allowed_item_states,
    copy_desktop_to_mobile,
    default_config,
    inspect_current_state,
    mobile_width_warning,
    is_exact_int,
    move_order_item,
    reset_profile_to_defaults,
    save_config,
    set_group_mode,
    set_item_state,
    set_profile_mode,
    set_profile_option,
)
from .platform import detect_environment, resolve_profile

ADDON_VERSION = Path(__file__).with_name("version.txt").read_text(encoding="ascii").strip()

# PR 4: Bottom placement and Keyboard Auto-Hide UI controls enabled.
SHOW_PR4_CONTROLS: bool = True
TOUCH_MIN_HEIGHT_PT = 44
PHONE_MIN_WIDTH_PT = 375
DIALOG_MAX_WIDTH_PT = 480
DIALOG_MAX_HEIGHT_PT = 700
PREVIEW_MAX_WIDTH_PT = 460
PREVIEW_MAX_HEIGHT_PT = 420
COMPACT_MARGIN_PT = 8
ORDER_CARD_MARGIN_PT = 4
ROW_SPACING_PT = 6
ORDER_MOVE_BTN_WIDTH_PT = 48
ORDER_ROW_MIN_COMBO_WIDTH_PT = 120
ORDER_MOVE_UP_TEXT = "↑"
ORDER_MOVE_DOWN_TEXT = "↓"
ORDER_MOVE_UP_ACCESSIBLE_NAME = "Up"
ORDER_MOVE_DOWN_ACCESSIBLE_NAME = "Down"
ORDER_MOVE_DESKTOP_QSS = "QPushButton { padding-left: 0px; padding-right: 0px; }"
SETTINGS_TAB_BAR_QSS = (
    "QTabBar::tab { min-height: 44px; padding: 0px 8px; }"
    "QTabBar::scroller { width: 88px; }"
    "QTabBar QToolButton { min-width: 44px; min-height: 44px; }"
)
REPLACE_PROTECTED_LABEL = "Replace Protected Config with Clean v2 Defaults..."
SETTINGS_TAB_TITLES = ("General", "Appearance", "Groups", "Order")
UPDATE_CHANNEL_STABLE_HINT = "Recommended: Regular users should stay on the Stable update channel."


def compute_bounded_dialog_size(
    available_width: Optional[int],
    available_height: Optional[int],
    *,
    max_width: int = DIALOG_MAX_WIDTH_PT,
    max_height: int = DIALOG_MAX_HEIGHT_PT,
) -> tuple[int, int]:
    """Clamp initial dialog dimensions to available screen bounds for phone widths."""
    if isinstance(available_width, int) and not isinstance(available_width, bool) and available_width > 0:
        width = min(max_width, available_width)
    else:
        width = min(max_width, PHONE_MIN_WIDTH_PT)
    if isinstance(available_height, int) and not isinstance(available_height, bool) and available_height > 0:
        height = min(max_height, available_height)
    else:
        height = min(max_height, 640)
    return (width, height)


def uses_native_settings_picker() -> bool:
    """True when Settings combos open a Kioku/iOS native picker overlay."""
    env = detect_environment()
    return env.kioku_loaded or env.sys_platform == "ios"


def detect_default_edited_profile(available_width: Optional[float] = None) -> ProfileName:
    """Return the auto-detected Edited Profile, preferring Mobile as fallback."""
    try:
        env = detect_environment(available_width=available_width)
        detected = resolve_profile("auto", env)
    except Exception as exc:
        logger.warning("Could not detect the default Edited Profile: %s", exc)
        return "mobile"
    if detected == "desktop":
        return "desktop"
    return "mobile"


def _kioku_keyboard_overlap(widget: Any) -> Optional[int]:
    windows = sys.modules.get("kioku.windows")
    overlap_fn = getattr(windows, "keyboard_overlap", None)
    if not callable(overlap_fn):
        return None
    try:
        return max(0, int(overlap_fn(widget)))
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.debug("Kioku Fastbar: keyboard_overlap failed: %s", exc)
        return None


def _safe_bottom(widget: Any) -> int:
    try:
        handle = widget.windowHandle()
        return 0 if handle is None else max(0, int(handle.safeAreaMargins().bottom()))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return 0


def _widget_height(widget: Any) -> int:
    height = widget.height
    return int(height() if callable(height) else (height or 0))


def _keep_kioku_resting_bottom(layout: Any, rect: Any) -> Any:
    """Keep the outer layout on the resting safe bottom while a native panel overlaps."""
    parent = layout.parentWidget()
    if parent is None:
        return rect
    try:
        inset = max(0, _widget_height(parent) - 1 - int(rect.bottom()))
        overlap = _kioku_keyboard_overlap(parent)
        if overlap == 0:
            layout._rest_inset = inset
            return rect
        # Kioku adds the panel to the window's bottom margin. Extend only our
        # layout back under it, keeping Kioku's title bar and side insets.
        rest = _safe_bottom(parent) or layout._rest_inset
        # Without an overlap signal the initial zero may precede the safe area.
        if overlap is None and not rest:
            layout._rest_inset = inset
            return rect
        if rest is not None and inset > rest:
            return rect.adjusted(0, 0, 0, inset - rest)
        if overlap is None:
            layout._rest_inset = inset
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.debug("Kioku Fastbar: resting bottom layout skipped: %s", exc)
    return rect


def estimate_order_row_min_width_pt() -> int:
    """Minimum horizontal width required by a stacked Toolbar Order row card."""
    return (
        2 * COMPACT_MARGIN_PT
        + 2 * COMPACT_MARGIN_PT
        + 2 * ORDER_CARD_MARGIN_PT
        + ORDER_ROW_MIN_COMBO_WIDTH_PT
        + 3 * ORDER_MOVE_BTN_WIDTH_PT
        + 3 * ROW_SPACING_PT
    )


def _available_screen_size(parent: Any, app_cls: Any) -> tuple[Optional[int], Optional[int]]:
    """Best-effort query for available screen geometry without failing in headless stubs."""
    screen = None
    if parent is not None and hasattr(parent, "screen"):
        try:
            screen = parent.screen()
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: parent.screen() unavailable: %s", exc)
            screen = None
    if screen is None and hasattr(app_cls, "primaryScreen"):
        try:
            screen = app_cls.primaryScreen()
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: primaryScreen() unavailable: %s", exc)
            screen = None
    if screen is None or not hasattr(screen, "availableGeometry"):
        return (None, None)
    try:
        geom = screen.availableGeometry()
        w = int(geom.width()) if hasattr(geom, "width") else None
        h = int(geom.height()) if hasattr(geom, "height") else None
        return (w, h)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.debug("Kioku Fastbar: screen.availableGeometry() unavailable: %s", exc)
        return (None, None)


def clear_layout_recursive(lay: Any) -> None:
    """Recursively clear widgets AND nested sub-layouts to avoid overlapping/leaked rows."""
    while lay.count():
        item = lay.takeAt(0)
        if item is None:
            continue
        sub = item.layout()
        if sub is not None:
            clear_layout_recursive(sub)
            if hasattr(sub, "deleteLater"):
                sub.deleteLater()
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()


class SettingsDialogController:
    """Headless-testable controller backing ``FastbarSettingsDialog``."""

    def __init__(
        self,
        addon_manager: Any,
        active_addon_id: str,
        *,
        resolve_addon_id: Optional[Callable[[], str]] = None,
        on_saved_config: Optional[Callable[[dict[str, Any]], None]] = None,
        available_width: Optional[float] = None,
    ) -> None:
        self._addon_manager = addon_manager
        self._addon_id = active_addon_id
        self._resolve_addon_id = resolve_addon_id
        self._on_saved_config = on_saved_config
        self._available_width = available_width
        self.classification: ConfigClassification = inspect_current_state(addon_manager, active_addon_id)
        self.opened_revision: MetaRevision = self.classification.revision
        self.source_revision: Optional[MetaRevision] = self.classification.source_revision
        self.draft: dict[str, Any] = copy.deepcopy(self.classification.config)
        self.active_profile = self._read_edited_profile()
        self.last_message: str = ""
        self.last_conflict: bool = False

    @property
    def _edited_profile_path(self) -> Path:
        return Path(self.opened_revision.meta_path).parent / "user_files" / "edited_profile.txt"

    def _read_edited_profile(self) -> ProfileName:
        if self._addon_id != LEGACY_PACKAGE_ID:
            try:
                stored = self._edited_profile_path.read_bytes().strip()
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning("Could not read the last Edited Profile: %s", exc)
            else:
                if stored == b"mobile":
                    return "mobile"
                if stored == b"desktop":
                    return "desktop"
        return detect_default_edited_profile(self._available_width)

    def select_edited_profile(self, profile: Any) -> bool:
        """Switch views and remember the selection when Settings is writable."""
        if profile not in ("desktop", "mobile") or profile == self.active_profile:
            return False
        self.active_profile = profile
        if self.is_editable:
            self._remember_edited_profile(profile)
        return True

    def _remember_edited_profile(self, profile: ProfileName) -> None:
        try:
            live_id = self._resolve_addon_id() if self._resolve_addon_id is not None else self._addon_id
        except Exception as exc:
            logger.warning("Could not resolve the package for Edited Profile: %s", exc)
            return
        if live_id != self._addon_id or live_id == LEGACY_PACKAGE_ID:
            return

        try:
            live = inspect_current_state(self._addon_manager, live_id)
            if live.tier != "writable" or live.revision.meta_path != self.opened_revision.meta_path:
                return
            path = self._edited_profile_path
            path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=path.parent) as staging:
                candidate = Path(staging) / path.name
                candidate.write_text(profile, encoding="utf-8")
                candidate.replace(path)
        except OSError as exc:
            logger.warning("Could not remember the last Edited Profile: %s", exc)

    @property
    def tier(self) -> ProtectionTier:
        return self.classification.tier

    @property
    def reason(self) -> str:
        return self.classification.reason

    @property
    def is_read_only(self) -> bool:
        return self.tier != "writable"

    @property
    def is_editable(self) -> bool:
        return (not self.is_read_only) and (not self.last_conflict)

    @property
    def can_replace_protected(self) -> bool:
        return (
            self.tier == "protected"
            and self._addon_id != LEGACY_PACKAGE_ID
            and self.opened_revision.state == META_OK_DICT
        )

    @property
    def mobile_width_hint(self) -> Optional[str]:
        return mobile_width_warning(self.draft)

    def _sync_after_verified_write(self, res: SaveResult) -> SaveResult:
        # Rebuild model and next expected revision coherently from one disk snapshot.
        fresh = inspect_current_state(self._addon_manager, self._addon_id)
        if res.new_revision is None or fresh.revision != res.new_revision or fresh.tier != "writable":
            # Never rebase opened_revision or report success on post-write divergence.
            # Keep the stale expected revision so any direct retry is rejected with zero writes.
            msg = "Configuration changed on disk immediately after write. Reload to review live state."
            self.last_conflict = True
            self.last_message = msg
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="post_write_conflict",
                message=msg,
            )
        self.classification = fresh
        self.opened_revision = fresh.revision
        self.source_revision = fresh.source_revision
        self.draft = copy.deepcopy(fresh.config)
        self.last_conflict = False
        self.last_message = res.message
        if self._on_saved_config is not None:
            self._on_saved_config(copy.deepcopy(fresh.config))
        return res

    def reload_from_disk(self) -> ConfigClassification:
        """Read-only reload discarding stale draft and refreshing expected revision."""
        fresh = inspect_current_state(self._addon_manager, self._addon_id)
        self.classification = fresh
        self.opened_revision = fresh.revision
        self.source_revision = fresh.source_revision
        self.draft = copy.deepcopy(fresh.config)
        self.last_conflict = False
        self.last_message = "Reloaded live configuration from disk."
        return fresh

    def update_profile_mode(self, mode: str) -> None:
        if self.is_editable:
            self.draft = set_profile_mode(self.draft, mode)

    def update_option(self, key: str, value: Any) -> None:
        if self.is_editable:
            self.draft = set_profile_option(self.draft, self.active_profile, key, value)

    def update_item_state(self, action_id: str, state: str) -> None:
        if self.is_editable:
            self.draft = set_item_state(self.draft, self.active_profile, action_id, state)

    def move_item(self, token: str, direction: str) -> None:
        if self.is_editable:
            self.draft = move_order_item(self.draft, self.active_profile, token, direction)  # type: ignore[arg-type]

    def reposition_item(self, token: str, position: int) -> bool:
        """Insert at the requested one-based position in the edited draft only."""
        if not self.is_editable:
            return False
        order = self.draft["profiles"][self.active_profile]["order"]
        if not is_exact_int(position) or token not in order or not 1 <= position <= len(order):
            return False
        source = order.index(token)
        if source == position - 1:
            return False
        order.insert(position - 1, order.pop(source))
        return True

    def update_group_mode(self, group_id: str, mode: str) -> None:
        if self.is_editable:
            self.draft = set_group_mode(self.draft, self.active_profile, group_id, mode)

    def copy_desktop_to_mobile(self) -> None:
        if self.is_editable:
            self.draft = copy_desktop_to_mobile(self.draft)

    def reset_active_profile(self) -> None:
        if self.is_editable:
            self.draft = reset_profile_to_defaults(self.draft, self.active_profile)

    def _persist(self) -> SaveResult:
        if self.last_conflict:
            msg = "Configuration conflict detected. Reload from disk before saving."
            self.last_message = msg
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="conflict_reload_required",
                message=msg,
            )
        res = save_config(
            self._addon_manager,
            self._addon_id,
            self.draft,
            expected=self.opened_revision,
            mode="normal",
            source=self.source_revision,
            resolve_addon_id=self._resolve_addon_id,
        )
        if res.saved:
            return self._sync_after_verified_write(res)
        self.last_conflict = bool(res.conflict)
        self.last_message = res.message
        return res

    def apply(self) -> SaveResult:
        return self._persist()

    def save(self) -> SaveResult:
        return self._persist()

    def make_replace_confirmation(self, *, approved: bool) -> ReplaceConfirmation:
        """Bind a single-use confirmation decision to the exact shown revision."""
        return ReplaceConfirmation(
            addon_id=self._addon_id,
            expected=self.opened_revision,
            approved=approved,
        )

    def replace_protected_config(self, confirmation: ReplaceConfirmation) -> SaveResult:
        if self.last_conflict:
            if isinstance(confirmation, ReplaceConfirmation):
                confirmation.consume()
            msg = "Configuration conflict detected. Reload from disk before replacing."
            self.last_message = msg
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="conflict_reload_required",
                message=msg,
            )
        res = save_config(
            self._addon_manager,
            self._addon_id,
            default_config(),
            expected=self.opened_revision,
            mode="replace",
            confirmation=confirmation,
            resolve_addon_id=self._resolve_addon_id,
        )
        if res.saved:
            return self._sync_after_verified_write(res)
        self.last_conflict = bool(res.conflict)
        self.last_message = res.message
        return res


def open_settings_dialog(
    parent: Any,
    addon_manager: Any,
    active_addon_id: str,
    *,
    resolve_addon_id: Optional[Callable[[], str]] = None,
    on_saved_config: Optional[Callable[[dict[str, Any]], None]] = None,
    on_check_updates: Optional[Callable[[str, Callable[[str], None]], None]] = None,
) -> bool:
    """Launch the tabbed Qt 6 ``FastbarSettingsDialog``."""
    from aqt.qt import (  # type: ignore[import-not-found]
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QTabWidget,
        QVBoxLayout,
        QWidget,
        Qt,
    )

    parent_width: Optional[float] = None
    if parent is not None:
        try:
            raw_width = getattr(parent, "width", None)
            width_value = raw_width() if callable(raw_width) else raw_width
            if isinstance(width_value, (int, float)) and not isinstance(width_value, bool) and width_value > 0:
                parent_width = float(width_value)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            parent_width = None

    avail_w, avail_h = _available_screen_size(parent, QApplication)
    if (
        parent_width is None
        and isinstance(avail_w, int)
        and not isinstance(avail_w, bool)
        and avail_w > 0
    ):
        parent_width = float(avail_w)

    ctrl = SettingsDialogController(
        addon_manager,
        active_addon_id,
        resolve_addon_id=resolve_addon_id,
        on_saved_config=on_saved_config,
        available_width=parent_width,
    )

    def _configure_label(lbl: Any) -> Any:
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)
        return lbl

    class _TouchCheckBox(QCheckBox):
        def hitButton(self, point: Any) -> bool:
            return self.rect().contains(point)

    native_picker = uses_native_settings_picker()

    class _SwipeComboBox(QComboBox):
        def __init__(self, parent: Any) -> None:
            super().__init__(parent)
            self._tap_start = None

        def mousePressEvent(self, event: Any) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                # Opening the picker on press would steal a slow swipe from QScroller.
                self._tap_start = event.position()
                event.accept()
            else:
                super().mousePressEvent(event)

        def mouseReleaseEvent(self, event: Any) -> None:
            if event.button() != Qt.MouseButton.LeftButton:
                super().mouseReleaseEvent(event)
                return
            start, self._tap_start = self._tap_start, None
            end = event.position()
            if (start is not None and self.rect().contains(end.toPoint())
                    and (end - start).manhattanLength() <= QApplication.startDragDistance()):
                self.showPopup()
            event.accept()

    def _configure_combo(combo: Any) -> Any:
        combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        combo.setMinimumWidth(0)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(6)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return combo

    def _configure_button(btn: Any) -> Any:
        btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        btn.setMinimumWidth(0)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return btn

    class _KiokuRestingBottomLayout(QVBoxLayout):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self._rest_inset: Optional[int] = None

        def setGeometry(self, rect: Any) -> None:
            super().setGeometry(_keep_kioku_resting_bottom(self, rect))

    dlg = QDialog(parent)
    dlg.setWindowTitle("Kioku Fastbar Settings")
    dlg.setMinimumWidth(0)
    dlg.resize(*compute_bounded_dialog_size(avail_w, avail_h))

    outer = _KiokuRestingBottomLayout(dlg) if native_picker else QVBoxLayout(dlg)
    outer.setContentsMargins(COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT)
    outer.setSpacing(ROW_SPACING_PT)

    banner = _configure_label(QLabel(dlg))
    outer.addWidget(banner)

    status_label = _configure_label(QLabel("", dlg))
    outer.addWidget(status_label)

    replace_btn = QPushButton("", dlg)
    replace_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
    replace_btn.setMinimumWidth(0)
    replace_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
    replace_btn.setAccessibleName(REPLACE_PROTECTED_LABEL)
    replace_btn.setToolTip(REPLACE_PROTECTED_LABEL)
    replace_btn_layout = QVBoxLayout(replace_btn)
    replace_btn_layout.setContentsMargins(COMPACT_MARGIN_PT, 4, COMPACT_MARGIN_PT, 4)
    replace_btn_layout.setSpacing(0)
    replace_btn_label = _configure_label(QLabel(REPLACE_PROTECTED_LABEL, replace_btn))
    replace_btn_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    replace_btn_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    replace_btn_layout.addWidget(replace_btn_label)
    outer.addWidget(replace_btn)

    tabs = QTabWidget(dlg)
    tabs.setMinimumWidth(0)
    if hasattr(tabs, "setUsesScrollButtons"):
        tabs.setUsesScrollButtons(True)
    try:
        from aqt.qt import QTabBar  # type: ignore[import-not-found]
    except ImportError:
        QTabBar = None  # type: ignore[misc,assignment]
    try:
        from aqt.qt import QTimer  # type: ignore[import-not-found]
    except ImportError:
        QTimer = None  # type: ignore[misc,assignment]
    if QTabBar is not None and hasattr(tabs, "setTabBar"):
        class _TouchTabBar(QTabBar):
            def tabSizeHint(self, index: int) -> Any:
                size = super().tabSizeHint(index)
                set_height = getattr(size, "setHeight", None)
                height_fn = getattr(size, "height", None)
                if callable(set_height) and callable(height_fn):
                    try:
                        set_height(max(int(height_fn()), TOUCH_MIN_HEIGHT_PT))
                    except (TypeError, ValueError):
                        pass
                return size

        try:
            # setTabBar must run before any tabs exist; QTabWidget takes ownership.
            tabs.setTabBar(_TouchTabBar())
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: custom settings tab bar skipped: %s", exc)
    if hasattr(tabs, "setStyleSheet"):
        tabs.setStyleSheet(SETTINGS_TAB_BAR_QSS)
    tab_bar_fn = getattr(tabs, "tabBar", None)
    if callable(tab_bar_fn):
        tab_bar = tab_bar_fn()
        if tab_bar is not None:
            if hasattr(tab_bar, "setMinimumHeight"):
                tab_bar.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            if hasattr(tab_bar, "setMinimumWidth"):
                tab_bar.setMinimumWidth(0)
            if hasattr(tab_bar, "setStyleSheet"):
                tab_bar.setStyleSheet(SETTINGS_TAB_BAR_QSS)
            if hasattr(tab_bar, "setExpanding"):
                try:
                    tab_bar.setExpanding(True)
                except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
                    logger.debug("Kioku Fastbar: expanding settings tabs skipped: %s", exc)
    tab_scrolls: list[Any] = []
    tab_containers: list[Any] = []
    tab_layouts: list[Any] = []
    for title in SETTINGS_TAB_TITLES:
        scroll = QScrollArea(tabs)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(0)
        container = QWidget(scroll)
        container.setMinimumWidth(0)
        content = QVBoxLayout(container)
        content.setContentsMargins(COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT)
        content.setSpacing(ROW_SPACING_PT)
        scroll.setWidget(container)
        tabs.addTab(scroll, title)
        tab_scrolls.append(scroll)
        tab_containers.append(container)
        tab_layouts.append(content)
    if native_picker:
        from aqt.qt import QScroller, QScrollerProperties  # type: ignore[import-not-found]

        for scroll in tab_scrolls:
            viewport = scroll.viewport()
            # Kioku finger drags reach Qt widgets as left-button input.
            QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.LeftMouseButtonGesture)
            scroller = QScroller.scroller(viewport)
            props = scroller.scrollerProperties()
            props.setScrollMetric(
                QScrollerProperties.ScrollMetric.HorizontalOvershootPolicy,
                QScrollerProperties.OvershootPolicy.OvershootAlwaysOff,
            )
            scroller.setScrollerProperties(props)
    tabs.setCurrentIndex(0)
    outer.addWidget(tabs, 1)

    width_hint_label = _configure_label(QLabel("", dlg))
    outer.addWidget(width_hint_label)

    footer_host = QWidget(dlg)
    footer_host.setMinimumWidth(0)
    footer = QGridLayout(footer_host)
    footer.setContentsMargins(0, 0, 0, 0)
    footer.setSpacing(ROW_SPACING_PT)
    apply_btn = _configure_button(QPushButton("Apply", footer_host))
    save_btn = _configure_button(QPushButton("Save", footer_host))
    reload_btn = _configure_button(QPushButton("Reload", footer_host))
    cancel_btn = _configure_button(QPushButton("Cancel", footer_host))
    footer.addWidget(apply_btn, 0, 0)
    footer.addWidget(save_btn, 0, 1)
    footer.addWidget(reload_btn, 1, 0)
    footer.addWidget(cancel_btn, 1, 1)
    outer.addWidget(footer_host)

    def _new_combo(parent: Any) -> Any:
        return _configure_combo(_SwipeComboBox(parent) if native_picker else QComboBox(parent))

    def _make_order_move_button(text: str, accessible_name: str, parent: Any) -> Any:
        btn = QPushButton(text, parent)
        btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        btn.setFixedWidth(ORDER_MOVE_BTN_WIDTH_PT)
        if not native_picker:
            # Desktop Anki's global QSS pads QPushButton horizontally enough to
            # clip a glyph out of a fixed-width button; Kioku keeps host styling.
            btn.setStyleSheet(ORDER_MOVE_DESKTOP_QSS)
        btn.setAccessibleName(accessible_name)
        btn.setToolTip(accessible_name)
        return btn

    def _reposition(token: str, title: str) -> None:
        from aqt.qt import QLineEdit  # type: ignore[import-not-found]

        order = ctrl.draft["profiles"][ctrl.active_profile]["order"]
        count = len(order)
        prompt = QDialog(dlg)
        prompt.setWindowTitle("Reposition")
        layout = QVBoxLayout(prompt)
        layout.addWidget(_configure_label(QLabel(f"Move {title} to position (1–{count})", prompt)))
        field = QLineEdit(prompt)
        field.setAccessibleName("Position")
        field.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        field.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
        field.setText(str(order.index(token) + 1))
        field.selectAll()
        layout.addWidget(field)
        buttons = QHBoxLayout()
        cancel = _configure_button(QPushButton("Cancel", prompt))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(prompt.reject)
        move = _configure_button(QPushButton("Move", prompt))
        move.setDefault(True)
        move.clicked.connect(prompt.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(move)
        layout.addLayout(buttons)

        def validate(text: str) -> None:
            # Keyboard hints alone cannot constrain paste or hardware keyboards.
            move.setEnabled(len(text) <= len(str(count)) and text.isascii()
                            and text.isdigit() and 1 <= int(text) <= count)

        field.textChanged.connect(validate)
        field.setFocus()
        try:
            if prompt.exec() and move.isEnabled() and ctrl.reposition_item(token, int(field.text())):
                _refresh_ui(f"reposition:{token}")
        finally:
            prompt.deleteLater()

    def _clear_layout(lay: Any) -> None:
        clear_layout_recursive(lay)

    def _state_label(action_id: str, st: str) -> str:
        if st == "pinned":
            return "Pinned"
        if st == "grouped":
            home = GROUP_SPECS[ACTION_SPECS[action_id].home_group].full_label
            return f"In {home}"
        if st == "more":
            return "In More"
        return "Hidden"

    def _refresh_width_hint() -> None:
        hint = ctrl.mobile_width_hint if ctrl.active_profile == "mobile" else None
        width_hint_label.setVisible(bool(hint))
        width_hint_label.setText(hint or "")
        width_hint_label.setStyleSheet("color: #b26a00; padding: 4px;" if hint else "")

    def _scroll_bar(area: Any) -> Any:
        getter = getattr(area, "verticalScrollBar", None)
        if not callable(getter):
            return None
        try:
            return getter()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None

    def _scroll_value(area: Any) -> int:
        bar = _scroll_bar(area)
        value_fn = getattr(bar, "value", None)
        if not callable(value_fn):
            return 0
        try:
            return int(value_fn())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return 0

    def _set_scroll_value(area: Any, value: int) -> None:
        bar = _scroll_bar(area)
        setter = getattr(bar, "setValue", None)
        if not callable(setter):
            return
        target = max(0, int(value))
        maximum_fn = getattr(bar, "maximum", None)
        if callable(maximum_fn):
            try:
                target = min(target, max(0, int(maximum_fn())))
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass
        try:
            setter(target)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass

    def _activate_tab_layouts() -> None:
        for lay in tab_layouts:
            activate = getattr(lay, "activate", None)
            if callable(activate):
                try:
                    activate()
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    pass
        for container in tab_containers:
            adjust = getattr(container, "adjustSize", None)
            if callable(adjust):
                try:
                    adjust()
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    pass

    def _restore_tab_scrolls(saved: list[int], skip_index: Optional[int] = None) -> None:
        _activate_tab_layouts()
        for idx, area in enumerate(tab_scrolls):
            if skip_index is not None and idx == skip_index:
                continue
            if idx < len(saved):
                _set_scroll_value(area, saved[idx])

    def _schedule_scroll_restore(saved: list[int], skip_index: Optional[int] = None) -> None:
        if QTimer is None or not hasattr(QTimer, "singleShot"):
            return
        snapshot = list(saved)

        def _restore_later() -> None:
            try:
                _restore_tab_scrolls(snapshot, skip_index)
            except RuntimeError:
                pass

        try:
            QTimer.singleShot(0, _restore_later)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: delayed settings scroll restore skipped: %s", exc)

    def _refresh_ui(focus_key: str = "") -> None:
        ro = ctrl.is_read_only
        editable = ctrl.is_editable
        if ro:
            conflict_note = (
                " Conflict detected: editing and replacement are locked until you click Reload."
                if ctrl.last_conflict
                else ""
            )
            banner.setText(
                f"Read-only ({ctrl.tier}: {ctrl.reason}). "
                f"{ctrl.classification.warning or 'Automatic and interactive writes are disabled.'}"
                f"{conflict_note}"
            )
            banner.setStyleSheet("background-color: #5c2d2d; color: #ffffff; padding: 8px; border-radius: 4px;")
        elif ctrl.last_conflict:
            banner.setText(
                "Conflict detected: configuration changed on disk. "
                "Editing is locked until you click Reload."
            )
            banner.setStyleSheet("background-color: #6d4c00; color: #ffffff; padding: 8px; border-radius: 4px;")
        else:
            banner.setText(f"Editing settings ({ctrl.reason}).")
            banner.setStyleSheet("padding: 4px;")

        replace_btn.setVisible(ctrl.can_replace_protected)
        replace_btn.setEnabled(ctrl.can_replace_protected and not ctrl.last_conflict)
        apply_btn.setEnabled(editable)
        save_btn.setEnabled(editable)
        reload_btn.setEnabled(True)
        cancel_btn.setEnabled(True)

        _refresh_width_hint()
        active_index = tabs.currentIndex()
        if not 0 <= active_index < len(tab_scrolls):
            active_index = 0
        active_scroll = tab_scrolls[active_index]
        active_container = tab_containers[active_index]
        saved_positions = [_scroll_value(area) for area in tab_scrolls]
        if focus_key:
            # Detaching a focused row otherwise walks Qt focus down every remaining row.
            active_scroll.setFocus()
        repositioning = focus_key.startswith("reposition:")
        if repositioning:
            # Show rebuilt rows together so Qt computes their geometry and
            # scrollbar range before we reveal the destination.
            active_container.hide()
        for lay in tab_layouts:
            _clear_layout(lay)

        general = tab_layouts[0]
        appearance = tab_layouts[1]
        groups_lay = tab_layouts[2]
        order_lay = tab_layouts[3]
        general_box = tab_containers[0]
        appearance_box = tab_containers[1]
        groups_box = tab_containers[2]
        order_box = tab_containers[3]

        general.addWidget(_configure_label(QLabel(f"Kioku Fastbar v{ADDON_VERSION}", general_box)))

        # Global profile mode
        pm_label = _configure_label(QLabel("Global Profile Mode", general_box))
        pm_combo = _new_combo(general_box)
        for val, text in (("auto", "Auto"), ("desktop", "Force Desktop"), ("mobile", "Force Mobile")):
            pm_combo.addItem(text, val)
        pm_combo.setCurrentIndex(max(0, pm_combo.findData(ctrl.draft["profile_mode"])))
        pm_combo.setEnabled(editable)
        pm_combo.currentIndexChanged.connect(lambda _i: ctrl.update_profile_mode(str(pm_combo.currentData())))
        general.addWidget(pm_label)
        general.addWidget(pm_combo)

        # Active edited profile selector (remains active as a view switcher during lock)
        ep_label = _configure_label(QLabel("Edited Profile", general_box))
        ep_combo = _new_combo(general_box)
        ep_combo.addItem("Desktop", "desktop")
        ep_combo.addItem("Mobile", "mobile")
        ep_combo.setCurrentIndex(0 if ctrl.active_profile == "desktop" else 1)

        def _on_profile_changed(_i: int) -> None:
            if ctrl.select_edited_profile(ep_combo.currentData()):
                _refresh_ui("profile")

        ep_combo.currentIndexChanged.connect(_on_profile_changed)
        general.addWidget(ep_label)
        general.addWidget(ep_combo)

        channel = _new_combo(general_box)
        channel.addItem("Stable", "stable")
        channel.addItem("Nightly", "nightly")
        raw_channel = ctrl.draft.get("update_channel")
        selected_channel = "nightly" if raw_channel in ("nightly", "dev") else "stable"
        channel.setCurrentIndex(max(0, channel.findData(selected_channel)))
        channel.setEnabled(editable)
        channel.currentIndexChanged.connect(
            lambda _i: ctrl.draft.update(update_channel=channel.currentData()) if ctrl.is_editable else None
        )
        general.addWidget(_configure_label(QLabel("Update Channel", general_box)))
        general.addWidget(channel)
        channel_hint = _configure_label(QLabel(UPDATE_CHANNEL_STABLE_HINT, general_box))
        channel_hint.setStyleSheet("padding: 4px;")
        general.addWidget(channel_hint)

        def _on_check_updates_clicked() -> None:
            if not ctrl.is_editable:
                return
            raw_ch = ctrl.draft.get("update_channel")
            chosen = "nightly" if raw_ch in ("nightly", "dev") else "stable"
            status_label.setText(f"Checking for {chosen} updates...")
            status_label.setStyleSheet("")

            def _report_result(message: str) -> None:
                try:
                    status_label.setText(str(message))
                    if "installed" in str(message).lower():
                        status_label.setStyleSheet("color: #2e7d32;")
                    elif "could not" in str(message).lower():
                        status_label.setStyleSheet("color: #c62828;")
                    else:
                        status_label.setStyleSheet("")
                except RuntimeError:
                    pass

            if on_check_updates is not None:
                on_check_updates(chosen, _report_result)
                return
            mw = getattr(sys.modules.get("aqt"), "mw", None)
            if mw is None:
                _report_result("Update checks require a running Anki session.")
                return
            from . import updater

            updater.launch(mw, manual=True, channel=chosen, on_result=_report_result)

        check_updates_btn = _configure_button(QPushButton("Check for Updates", general_box))
        check_updates_btn.setEnabled(editable)
        check_updates_btn.clicked.connect(_on_check_updates_clicked)
        general.addWidget(check_updates_btn)

        automatic = _TouchCheckBox("Automatically update Fastbar", general_box)
        automatic.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        automatic.setMinimumWidth(0)
        automatic.setChecked(ctrl.draft["auto_update"])
        automatic.setEnabled(editable)
        automatic.toggled.connect(
            lambda checked: ctrl.draft.update(auto_update=bool(checked)) if ctrl.is_editable else None
        )
        general.addWidget(automatic)

        # Utility buttons
        copy_btn = _configure_button(QPushButton("Copy Desktop to Mobile", general_box))
        copy_btn.setEnabled(editable)
        copy_btn.clicked.connect(lambda: (ctrl.copy_desktop_to_mobile(), _refresh_ui("copy")))
        general.addWidget(copy_btn)

        reset_btn = _configure_button(QPushButton("Reset Profile to Defaults", general_box))
        reset_btn.setEnabled(editable)
        reset_btn.clicked.connect(lambda: (ctrl.reset_active_profile(), _refresh_ui("reset")))
        general.addWidget(reset_btn)

        prof = ctrl.draft["profiles"][ctrl.active_profile]

        # Boolean options
        for key, title in (
            ("visible_by_default", "Show toolbar by default"),
            ("selection_dimming", "Selection dimming"),
            ("confirm_delete", "Confirm before deleting"),
        ):
            cb = _TouchCheckBox(title, appearance_box)
            cb.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            cb.setMinimumWidth(0)
            cb.setChecked(bool(prof[key]))
            cb.setEnabled(editable)
            cb.toggled.connect(lambda checked, k=key: ctrl.update_option(k, bool(checked)))
            appearance.addWidget(cb)

        # Density
        d_combo = _new_combo(appearance_box)
        for val, text in (("short_labels", "Short Labels"), ("compact", "Compact (Icons Only)"), ("full_labels", "Full Labels")):
            d_combo.addItem(text, val)
        d_combo.setCurrentIndex(max(0, d_combo.findData(prof["density"])))
        d_combo.setEnabled(editable)
        d_combo.currentIndexChanged.connect(lambda _i: (ctrl.update_option("density", str(d_combo.currentData())), _refresh_width_hint()))
        appearance.addWidget(_configure_label(QLabel("Density", appearance_box)))
        appearance.addWidget(d_combo)

        # Size preset
        s_combo = _new_combo(appearance_box)
        for val, text in (("small", "Small"), ("medium", "Medium"), ("large", "Large")):
            s_combo.addItem(text, val)
        s_combo.setCurrentIndex(max(0, s_combo.findData(prof["size_preset"])))
        s_combo.setEnabled(editable)
        s_combo.currentIndexChanged.connect(lambda _i: ctrl.update_option("size_preset", str(s_combo.currentData())))
        appearance.addWidget(_configure_label(QLabel("Size Preset", appearance_box)))
        appearance.addWidget(s_combo)

        if SHOW_PR4_CONTROLS:
            p_combo = _new_combo(appearance_box)
            p_combo.addItem("Top", "top")
            p_combo.addItem("Bottom", "bottom")
            p_combo.setCurrentIndex(0 if prof["placement"] == "top" else 1)
            p_combo.setEnabled(editable)
            p_combo.currentIndexChanged.connect(lambda _i: ctrl.update_option("placement", str(p_combo.currentData())))
            appearance.addWidget(_configure_label(QLabel("Placement", appearance_box)))
            appearance.addWidget(p_combo)

            kb_cb = _TouchCheckBox("Auto-hide when keyboard opens", appearance_box)
            kb_cb.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            kb_cb.setMinimumWidth(0)
            kb_cb.setChecked(bool(prof["keyboard_auto_hide"]))
            kb_cb.setEnabled(editable)
            kb_cb.toggled.connect(lambda checked: ctrl.update_option("keyboard_auto_hide", bool(checked)))
            appearance.addWidget(kb_cb)

        # Group modes (single-column stacked for narrow phone widths)
        groups_lay.addWidget(_configure_label(QLabel("Group Display Modes", groups_box)))
        for gid in GROUP_IDS:
            groups_lay.addWidget(_configure_label(QLabel(GROUP_SPECS[gid].full_label, groups_box)))
            gc = _new_combo(groups_box)
            gc.addItem("Grouped Dropdown", "dropdown")
            gc.addItem("Individual Buttons", "individual")
            gc.setCurrentIndex(0 if prof["group_modes"][gid] == "dropdown" else 1)
            gc.setEnabled(editable)
            gc.currentIndexChanged.connect(
                lambda _i, g=gid, c=gc: (ctrl.update_group_mode(g, str(c.currentData())), _refresh_width_hint())
            )
            groups_lay.addWidget(gc)

        # Ordered list of both group anchors and action items (two-line stacked cards, zero drag-and-drop).
        order_lay.addWidget(_configure_label(QLabel("Toolbar Order & Placement", order_box)))
        order: list[str] = list(prof["order"])
        focus_targets = {"profile": ep_combo, "copy": copy_btn, "reset": reset_btn}
        for idx, token in enumerate(order):
            if token not in GROUP_SPECS and token not in ACTION_SPECS:
                continue
            row_card = QWidget(order_box)
            row_card.setMinimumWidth(0)
            card_layout = QVBoxLayout(row_card)
            card_layout.setContentsMargins(
                ORDER_CARD_MARGIN_PT,
                ORDER_CARD_MARGIN_PT,
                ORDER_CARD_MARGIN_PT,
                ORDER_CARD_MARGIN_PT,
            )
            card_layout.setSpacing(4)

            title = f"[Group] {GROUP_SPECS[token].full_label}" if token in GROUP_SPECS else ACTION_SPECS[token].full_label
            lbl = _configure_label(QLabel(f"{idx + 1}. {title}", row_card))
            card_layout.addWidget(lbl)

            controls_row = QHBoxLayout()
            controls_row.setContentsMargins(0, 0, 0, 0)
            controls_row.setSpacing(ROW_SPACING_PT)
            if token in ACTION_SPECS:
                st_combo = _new_combo(row_card)
                for st in allowed_item_states(token):
                    st_combo.addItem(_state_label(token, st), st)
                st_combo.setCurrentIndex(max(0, st_combo.findData(prof["item_states"][token])))
                st_combo.setEnabled(editable)
                st_combo.currentIndexChanged.connect(
                    lambda _i, aid=token, c=st_combo: (ctrl.update_item_state(aid, str(c.currentData())), _refresh_width_hint())
                )
                controls_row.addWidget(st_combo, 1)
            else:
                controls_row.addStretch(1)

            up_btn = _make_order_move_button(ORDER_MOVE_UP_TEXT, ORDER_MOVE_UP_ACCESSIBLE_NAME, row_card)
            up_btn.setEnabled(editable and idx > 0)
            up_btn.clicked.connect(lambda _c=False, t=token: (ctrl.move_item(t, "up"), _refresh_ui(f"up:{t}")))

            down_btn = _make_order_move_button(ORDER_MOVE_DOWN_TEXT, ORDER_MOVE_DOWN_ACCESSIBLE_NAME, row_card)
            down_btn.setEnabled(editable and idx < len(order) - 1)
            down_btn.clicked.connect(lambda _c=False, t=token: (ctrl.move_item(t, "down"), _refresh_ui(f"down:{t}")))
            focus_targets[f"up:{token}"] = up_btn if idx else down_btn
            focus_targets[f"down:{token}"] = down_btn if idx < len(order) - 1 else up_btn

            controls_row.addWidget(up_btn)
            controls_row.addWidget(down_btn)
            reposition = _make_order_move_button("…", f"Reposition {title}", row_card)
            reposition.setEnabled(editable and len(order) > 1)
            reposition.clicked.connect(lambda _c=False, t=token, name=title: _reposition(t, name))
            focus_targets[f"reposition:{token}"] = reposition
            controls_row.addWidget(reposition)
            card_layout.addLayout(controls_row)
            order_lay.addWidget(row_card)

        if focus_key:
            if repositioning:
                active_container.show()
            focus_targets[focus_key].setFocus()
            if repositioning:
                ensure_visible = getattr(active_scroll, "ensureWidgetVisible", None)
                if callable(ensure_visible):
                    ensure_visible(focus_targets[focus_key])
        skip_index = active_index if repositioning else None
        _restore_tab_scrolls(saved_positions, skip_index)
        _schedule_scroll_restore(saved_positions, skip_index)

    def _on_replace_clicked() -> None:
        if not ctrl.can_replace_protected or ctrl.last_conflict:
            return
        preview = QDialog(dlg)
        preview.setWindowTitle("Replace Protected Config?")
        preview.setMinimumWidth(0)
        preview.resize(
            *compute_bounded_dialog_size(
                avail_w,
                avail_h,
                max_width=PREVIEW_MAX_WIDTH_PT,
                max_height=PREVIEW_MAX_HEIGHT_PT,
            )
        )
        pv_layout = QVBoxLayout(preview)
        pv_layout.setContentsMargins(COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT, COMPACT_MARGIN_PT)
        pv_layout.setSpacing(ROW_SPACING_PT)
        pv_layout.addWidget(
            _configure_label(
                QLabel(
                    "Current protected configuration (read-only). Replace it with clean v2 defaults?",
                    preview,
                )
            )
        )
        ro_text = QPlainTextEdit(preview)
        ro_text.setReadOnly(True)
        ro_text.setMinimumWidth(0)
        ro_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        ro_text.setPlainText(
            ctrl.opened_revision.raw_bytes.decode("utf-8", errors="replace")
            if isinstance(ctrl.opened_revision.raw_bytes, (bytes, bytearray))
            else json.dumps(ctrl.classification.config, indent=2)
        )
        pv_layout.addWidget(ro_text, 1)

        pv_btn_layout = QVBoxLayout()
        pv_btn_layout.setContentsMargins(0, 0, 0, 0)
        pv_btn_layout.setSpacing(ROW_SPACING_PT)
        cancel_action_btn = _configure_button(QPushButton("Cancel", preview))
        replace_action_btn = _configure_button(QPushButton("Replace with Defaults", preview))
        cancel_action_btn.setDefault(True)
        cancel_action_btn.setAutoDefault(True)
        cancel_action_btn.setFocus()
        replace_action_btn.setDefault(False)
        replace_action_btn.setAutoDefault(False)
        pv_btn_layout.addWidget(cancel_action_btn)
        pv_btn_layout.addWidget(replace_action_btn)
        pv_layout.addLayout(pv_btn_layout)

        approved_holder = [False]
        replace_action_btn.clicked.connect(lambda: (approved_holder.__setitem__(0, True), preview.accept()))
        cancel_action_btn.clicked.connect(preview.reject)
        try:
            accepted = bool(preview.exec())
        finally:
            preview.deleteLater()
        approved = accepted and approved_holder[0]
        conf = ctrl.make_replace_confirmation(approved=approved)
        res = ctrl.replace_protected_config(conf)
        ok = bool(res.saved and not ctrl.last_conflict)
        status_label.setText(res.message if ok else f"Replace blocked ({res.reason}): {res.message}")
        status_label.setStyleSheet("color: #2e7d32;" if ok else "color: #c62828;")
        _refresh_ui()

    def _on_apply() -> None:
        res = ctrl.apply()
        ok = bool(res.saved and not ctrl.last_conflict)
        status_label.setText(res.message if ok else f"Apply blocked ({res.reason}): {res.message}")
        status_label.setStyleSheet("color: #2e7d32;" if ok else "color: #c62828;")
        _refresh_ui()

    def _on_save() -> None:
        res = ctrl.save()
        if res.saved and not ctrl.last_conflict:
            dlg.accept()
            return
        status_label.setText(f"Save blocked ({res.reason}): {res.message}")
        status_label.setStyleSheet("color: #c62828;")
        _refresh_ui()

    def _on_reload() -> None:
        ctrl.reload_from_disk()
        status_label.setText(ctrl.last_message)
        status_label.setStyleSheet("")
        _refresh_ui()

    replace_btn.clicked.connect(_on_replace_clicked)
    reload_btn.clicked.connect(_on_reload)
    apply_btn.clicked.connect(_on_apply)
    save_btn.clicked.connect(_on_save)
    cancel_btn.clicked.connect(dlg.reject)

    _refresh_ui()
    return bool(dlg.exec())
