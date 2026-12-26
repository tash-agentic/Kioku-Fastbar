# -*- coding: utf-8 -*-
"""Single-column touch-friendly FastbarSettingsDialog and headless controller.

Routes every write through ``src/config.py:save_config(...)`` with immutable
revision checking and single-use confirmation for readable protected replacement.
Zero drag-and-drop; ``>= 44 pt`` rows/controls for touch ergonomics.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable, Optional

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
    move_order_item,
    reset_profile_to_defaults,
    save_config,
    set_group_mode,
    set_item_state,
    set_profile_mode,
    set_profile_option,
)

# Intermediate PR 3 boundary: PR 4 enables Placement & Keyboard Auto-Hide UI controls.
SHOW_PR4_CONTROLS: bool = False
TOUCH_MIN_HEIGHT_PT = 44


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
    ) -> None:
        self._addon_manager = addon_manager
        self._addon_id = active_addon_id
        self._resolve_addon_id = resolve_addon_id
        self._on_saved_config = on_saved_config
        self.classification: ConfigClassification = inspect_current_state(addon_manager, active_addon_id)
        self.opened_revision: MetaRevision = self.classification.revision
        self.source_revision: Optional[MetaRevision] = self.classification.source_revision
        self.draft: dict[str, Any] = copy.deepcopy(self.classification.config)
        self.active_profile: ProfileName = "desktop"
        self.last_message: str = ""
        self.last_conflict: bool = False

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
    def can_replace_protected(self) -> bool:
        return (
            self.tier == "protected"
            and self._addon_id != LEGACY_PACKAGE_ID
            and self.opened_revision.state == META_OK_DICT
        )

    @property
    def mobile_width_hint(self) -> Optional[str]:
        return mobile_width_warning(self.draft)

    def _sync_after_verified_write(self, res: SaveResult) -> None:
        # Rebuild model and next expected revision coherently from one disk snapshot.
        fresh = inspect_current_state(self._addon_manager, self._addon_id)
        if res.new_revision is None or fresh.revision != res.new_revision or fresh.tier != "writable":
            self.classification = fresh
            self.opened_revision = fresh.revision
            self.source_revision = fresh.source_revision
            self.last_conflict = True
            self.last_message = "Configuration changed on disk immediately after write. Reload to review live state."
            return
        self.classification = fresh
        self.opened_revision = fresh.revision
        self.source_revision = fresh.source_revision
        self.draft = copy.deepcopy(fresh.config)
        self.last_conflict = False
        self.last_message = res.message
        if self._on_saved_config is not None:
            self._on_saved_config(copy.deepcopy(fresh.config))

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
        if not self.is_read_only:
            self.draft = set_profile_mode(self.draft, mode)

    def update_option(self, key: str, value: Any) -> None:
        if not self.is_read_only:
            self.draft = set_profile_option(self.draft, self.active_profile, key, value)

    def update_item_state(self, action_id: str, state: str) -> None:
        if not self.is_read_only:
            self.draft = set_item_state(self.draft, self.active_profile, action_id, state)

    def move_item(self, token: str, direction: str) -> None:
        if not self.is_read_only:
            self.draft = move_order_item(self.draft, self.active_profile, token, direction)  # type: ignore[arg-type]

    def update_group_mode(self, group_id: str, mode: str) -> None:
        if not self.is_read_only:
            self.draft = set_group_mode(self.draft, self.active_profile, group_id, mode)

    def copy_desktop_to_mobile(self) -> None:
        if not self.is_read_only:
            self.draft = copy_desktop_to_mobile(self.draft)

    def reset_active_profile(self) -> None:
        if not self.is_read_only:
            self.draft = reset_profile_to_defaults(self.draft, self.active_profile)

    def _persist(self) -> SaveResult:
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
            self._sync_after_verified_write(res)
        else:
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
            self._sync_after_verified_write(res)
        else:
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
) -> bool:
    """Launch the single-column scrollable Qt 6 ``FastbarSettingsDialog``."""
    from aqt.qt import (  # type: ignore[import-not-found]
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QHBoxLayout,
        QLabel,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QVBoxLayout,
        QWidget,
    )

    ctrl = SettingsDialogController(
        addon_manager,
        active_addon_id,
        resolve_addon_id=resolve_addon_id,
        on_saved_config=on_saved_config,
    )

    dlg = QDialog(parent)
    dlg.setWindowTitle("Kioku Fastbar Settings")
    dlg.resize(540, 720)
    outer = QVBoxLayout(dlg)

    banner = QLabel(dlg)
    banner.setWordWrap(True)
    outer.addWidget(banner)

    status_label = QLabel("", dlg)
    status_label.setWordWrap(True)
    outer.addWidget(status_label)

    replace_btn = QPushButton("Replace Protected Config with Clean v2 Defaults...", dlg)
    replace_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
    outer.addWidget(replace_btn)

    scroll = QScrollArea(dlg)
    scroll.setWidgetResizable(True)
    container = QWidget(scroll)
    content = QVBoxLayout(container)
    scroll.setWidget(container)
    outer.addWidget(scroll, 1)

    width_hint_label = QLabel("", dlg)
    width_hint_label.setWordWrap(True)
    outer.addWidget(width_hint_label)

    btn_box = QDialogButtonBox(dlg)
    reload_btn = btn_box.addButton("Reload", QDialogButtonBox.ButtonRole.ResetRole)
    apply_btn = btn_box.addButton(QDialogButtonBox.StandardButton.Apply)
    save_btn = btn_box.addButton(QDialogButtonBox.StandardButton.Save)
    cancel_btn = btn_box.addButton(QDialogButtonBox.StandardButton.Cancel)
    for b in (reload_btn, apply_btn, save_btn, cancel_btn):
        b.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
    outer.addWidget(btn_box)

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

    def _refresh_ui() -> None:
        ro = ctrl.is_read_only
        if ro:
            banner.setText(
                f"Read-only ({ctrl.tier}: {ctrl.reason}). "
                f"{ctrl.classification.warning or 'Automatic and interactive writes are disabled.'}"
            )
            banner.setStyleSheet("background-color: #5c2d2d; color: #ffffff; padding: 8px; border-radius: 4px;")
        else:
            banner.setText(f"Editing Kioku Fastbar v2 settings ({ctrl.reason}).")
            banner.setStyleSheet("padding: 4px;")

        replace_btn.setVisible(ctrl.can_replace_protected)
        replace_btn.setEnabled(ctrl.can_replace_protected and not ctrl.last_conflict)
        apply_btn.setEnabled(not ro and not ctrl.last_conflict)
        save_btn.setEnabled(not ro and not ctrl.last_conflict)

        hint = ctrl.mobile_width_hint if ctrl.active_profile == "mobile" else None
        width_hint_label.setVisible(bool(hint))
        width_hint_label.setText(hint or "")
        width_hint_label.setStyleSheet("color: #b26a00; padding: 4px;" if hint else "")

        _clear_layout(content)

        # Global profile mode
        pm_label = QLabel("Global Profile Mode", container)
        pm_combo = QComboBox(container)
        pm_combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        for val, text in (("auto", "Auto"), ("desktop", "Force Desktop"), ("mobile", "Force Mobile")):
            pm_combo.addItem(text, val)
        pm_combo.setCurrentIndex(max(0, pm_combo.findData(ctrl.draft["profile_mode"])))
        pm_combo.setEnabled(not ro)
        pm_combo.currentIndexChanged.connect(lambda _i: ctrl.update_profile_mode(str(pm_combo.currentData())))
        content.addWidget(pm_label)
        content.addWidget(pm_combo)

        # Active edited profile selector
        ep_label = QLabel("Edited Profile", container)
        ep_combo = QComboBox(container)
        ep_combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        ep_combo.addItem("Desktop", "desktop")
        ep_combo.addItem("Mobile", "mobile")
        ep_combo.setCurrentIndex(0 if ctrl.active_profile == "desktop" else 1)

        def _on_profile_changed(_i: int) -> None:
            ctrl.active_profile = str(ep_combo.currentData())  # type: ignore[assignment]
            _refresh_ui()

        ep_combo.currentIndexChanged.connect(_on_profile_changed)
        content.addWidget(ep_label)
        content.addWidget(ep_combo)

        prof = ctrl.draft["profiles"][ctrl.active_profile]

        # Boolean options
        for key, title in (
            ("visible_by_default", "Show toolbar by default"),
            ("selection_dimming", "Selection dimming"),
            ("confirm_delete", "Confirm before deleting"),
        ):
            cb = QCheckBox(title, container)
            cb.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            cb.setChecked(bool(prof[key]))
            cb.setEnabled(not ro)
            cb.toggled.connect(lambda checked, k=key: ctrl.update_option(k, bool(checked)))
            content.addWidget(cb)

        # Density
        d_combo = QComboBox(container)
        d_combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        for val, text in (("short_labels", "Short Labels"), ("compact", "Compact (Icons Only)"), ("full_labels", "Full Labels")):
            d_combo.addItem(text, val)
        d_combo.setCurrentIndex(max(0, d_combo.findData(prof["density"])))
        d_combo.setEnabled(not ro)
        d_combo.currentIndexChanged.connect(lambda _i: (ctrl.update_option("density", str(d_combo.currentData())), _refresh_ui()))
        content.addWidget(QLabel("Density", container))
        content.addWidget(d_combo)

        # Size preset
        s_combo = QComboBox(container)
        s_combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        for val, text in (("small", "Small"), ("medium", "Medium"), ("large", "Large")):
            s_combo.addItem(text, val)
        s_combo.setCurrentIndex(max(0, s_combo.findData(prof["size_preset"])))
        s_combo.setEnabled(not ro)
        s_combo.currentIndexChanged.connect(lambda _i: ctrl.update_option("size_preset", str(s_combo.currentData())))
        content.addWidget(QLabel("Size Preset", container))
        content.addWidget(s_combo)

        # Group modes
        content.addWidget(QLabel("Group Display Modes", container))
        for gid in GROUP_IDS:
            row = QHBoxLayout()
            row.addWidget(QLabel(GROUP_SPECS[gid].full_label, container), 1)
            gc = QComboBox(container)
            gc.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            gc.addItem("Grouped Dropdown", "dropdown")
            gc.addItem("Individual Buttons", "individual")
            gc.setCurrentIndex(0 if prof["group_modes"][gid] == "dropdown" else 1)
            gc.setEnabled(not ro)
            gc.currentIndexChanged.connect(
                lambda _i, g=gid, c=gc: (ctrl.update_group_mode(g, str(c.currentData())), _refresh_ui())
            )
            row.addWidget(gc)
            content.addLayout(row)

        # Utility buttons
        copy_btn = QPushButton("Copy Desktop to Mobile", container)
        copy_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        copy_btn.setEnabled(not ro)
        copy_btn.clicked.connect(lambda: (ctrl.copy_desktop_to_mobile(), _refresh_ui()))
        content.addWidget(copy_btn)

        reset_btn = QPushButton("Reset Profile to Defaults", container)
        reset_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        reset_btn.setEnabled(not ro)
        reset_btn.clicked.connect(lambda: (ctrl.reset_active_profile(), _refresh_ui()))
        content.addWidget(reset_btn)

        # Ordered list of both group anchors and action items (Up/Down, zero drag-and-drop).
        content.addWidget(QLabel("Toolbar Order & Placement", container))
        order: list[str] = list(prof["order"])
        for idx, token in enumerate(order):
            if token not in GROUP_SPECS and token not in ACTION_SPECS:
                continue
            row = QHBoxLayout()
            title = f"[Group] {GROUP_SPECS[token].full_label}" if token in GROUP_SPECS else ACTION_SPECS[token].full_label
            lbl = QLabel(title, container)
            lbl.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            row.addWidget(lbl, 1)

            if token in ACTION_SPECS:
                st_combo = QComboBox(container)
                st_combo.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
                for st in allowed_item_states(token):
                    st_combo.addItem(_state_label(token, st), st)
                st_combo.setCurrentIndex(max(0, st_combo.findData(prof["item_states"][token])))
                st_combo.setEnabled(not ro)
                st_combo.currentIndexChanged.connect(
                    lambda _i, aid=token, c=st_combo: (ctrl.update_item_state(aid, str(c.currentData())), _refresh_ui())
                )
                row.addWidget(st_combo)

            up_btn = QPushButton("Up", container)
            up_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            up_btn.setEnabled(not ro and idx > 0)
            up_btn.clicked.connect(lambda _c=False, t=token: (ctrl.move_item(t, "up"), _refresh_ui()))
            down_btn = QPushButton("Down", container)
            down_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
            down_btn.setEnabled(not ro and idx < len(order) - 1)
            down_btn.clicked.connect(lambda _c=False, t=token: (ctrl.move_item(t, "down"), _refresh_ui()))
            row.addWidget(up_btn)
            row.addWidget(down_btn)
            content.addLayout(row)

    def _on_replace_clicked() -> None:
        if not ctrl.can_replace_protected or ctrl.last_conflict:
            return
        preview = QDialog(dlg)
        preview.setWindowTitle("Replace Protected Config?")
        preview.resize(520, 420)
        pv_layout = QVBoxLayout(preview)
        pv_layout.addWidget(
            QLabel(
                "Current protected configuration (read-only). Replace it with clean v2 defaults?",
                preview,
            )
        )
        ro_text = QPlainTextEdit(preview)
        ro_text.setReadOnly(True)
        ro_text.setPlainText(
            ctrl.opened_revision.raw_bytes.decode("utf-8", errors="replace")
            if isinstance(ctrl.opened_revision.raw_bytes, (bytes, bytearray))
            else json.dumps(ctrl.classification.config, indent=2)
        )
        pv_layout.addWidget(ro_text, 1)
        pv_buttons = QDialogButtonBox(preview)
        replace_action_btn = pv_buttons.addButton(
            "Replace with Defaults", QDialogButtonBox.ButtonRole.DestructiveRole
        )
        cancel_action_btn = pv_buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        replace_action_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        cancel_action_btn.setMinimumHeight(TOUCH_MIN_HEIGHT_PT)
        cancel_action_btn.setDefault(True)
        cancel_action_btn.setAutoDefault(True)
        replace_action_btn.setDefault(False)
        replace_action_btn.setAutoDefault(False)
        pv_layout.addWidget(pv_buttons)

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
        status_label.setText(res.message)
        status_label.setStyleSheet("color: #2e7d32;" if res.saved else "color: #c62828;")
        _refresh_ui()

    def _on_apply() -> None:
        res = ctrl.apply()
        status_label.setText(res.message if res.saved else f"Apply blocked ({res.reason}): {res.message}")
        status_label.setStyleSheet("color: #2e7d32;" if res.saved else "color: #c62828;")
        _refresh_ui()

    def _on_save() -> None:
        res = ctrl.save()
        if res.saved:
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
