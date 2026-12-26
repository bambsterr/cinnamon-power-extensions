"""GTK 3 user interface and tray integration for Power Profile Extensions."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator  # noqa: E402
except (ValueError, ImportError):  # pragma: no cover - depends on system packages
    AppIndicator = None

from . import __version__, autostart  # noqa: E402
from .config import (  # noqa: E402
    FALLBACK_PROFILE_ICON,
    PROFILES,
    Config,
    ConfigError,
    default_config_path,
    order_profiles,
    profile_icon,
    profile_label,
)
from .core import (  # noqa: E402
    Extension,
    PowerProfileWatcher,
    PowerState,
    apply_selection,
    discover_extensions,
    get_enabled_extensions,
    is_profile_change,
    open_cinnamon_settings,
)

log = logging.getLogger("powerext.ui")

APP_ID = "org.kinger.PowerProfileExtensions"
APP_NAME = "Power Profile Extensions"

CSS = b"""
.outer {
    padding: 16px 18px 14px 18px;
}
.info-bar {
    padding: 10px 14px;
    border-radius: 10px;
    background-color: alpha(@theme_fg_color, 0.05);
}
.info-caption {
    font-size: 9px;
    font-weight: bold;
    opacity: 0.55;
}
.info-profile {
    font-size: 16px;
    font-weight: bold;
}
.info-rule {
    font-size: 11px;
    opacity: 0.7;
}
.card {
    background-color: @theme_base_color;
    border: 1px solid alpha(@theme_fg_color, 0.14);
    border-radius: 10px;
}
.header-cell {
    padding: 12px 8px 10px 8px;
    background-color: alpha(@theme_fg_color, 0.035);
}
.header-cell-left {
    padding: 14px 14px 12px 16px;
    background-color: alpha(@theme_fg_color, 0.035);
}
.header-active {
    background-color: alpha(@theme_selected_bg_color, 0.14);
}
.corner-label {
    font-size: 10px;
    font-weight: bold;
    opacity: 0.55;
}
.corner-hint {
    font-size: 10px;
    opacity: 0.5;
}
.profile-name {
    font-size: 14px;
    font-weight: bold;
}
.state-label {
    font-size: 10px;
    opacity: 0.62;
}
.badge {
    font-size: 9px;
    font-weight: bold;
    padding: 1px 7px;
    border-radius: 8px;
    background-color: @theme_selected_bg_color;
    color: @theme_selected_fg_color;
}
.clear-button {
    padding: 0 3px;
    min-height: 14px;
    font-size: 10px;
    border: 1px solid alpha(@theme_fg_color, 0.38);
    border-radius: 4px;
    background-color: transparent;
    background-image: none;
    box-shadow: none;
    text-shadow: none;
    -gtk-icon-shadow: none;
}
.clear-button:hover {
    border-color: alpha(@theme_fg_color, 0.65);
    background-color: alpha(@theme_fg_color, 0.08);
}
.clear-button:active {
    border-color: alpha(@theme_fg_color, 0.65);
    background-color: alpha(@theme_fg_color, 0.15);
}
.row-cell-left {
    padding: 8px 14px 8px 16px;
}
.row-cell {
    padding: 8px 8px;
}
.ext-name {
    font-size: 13px;
    font-weight: bold;
}
.ext-uuid {
    font-size: 9px;
    opacity: 0.48;
    font-family: monospace;
}
.empty-label {
    padding: 28px 16px;
    opacity: 0.65;
}
.status {
    font-size: 11px;
    opacity: 0.78;
}
.status-error {
    color: #c0392b;
    opacity: 1;
}
"""


def install_css() -> None:
    """Install application CSS once for the default screen."""
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: "PowerExtensionsApplication", config_path: Path):
        super().__init__(application=app, title=APP_NAME)
        self.app = app
        self.set_default_size(900, 680)
        self.set_size_request(760, 520)
        self.set_icon_name("power-profile-balanced-symbolic")

        # ---- state -------------------------------------------------------
        self._watcher: PowerProfileWatcher | None = None
        self._indicator = None
        self._tray_header = None
        self._tray_apply = None
        self._updating_checks = False
        self._updating_autostart = False
        self._updating_hide_tray = False

        self._active_profile: str | None = None
        self._profiles: list[str] = list(PROFILES)
        self._column_profiles: list[str] = []
        self._extensions: list[Extension] = []
        self._enabled: set[str] = set()
        self._header_cells: dict[str, Gtk.Box] = {}
        self._check_buttons: dict[tuple[str, str], Gtk.CheckButton] = {}

        self.startup_warning: str | None = None
        try:
            self.config = Config.load(config_path)
        except ConfigError as exc:
            log.error("%s", exc)
            self.config = Config(config_path)
            self.startup_warning = (
                f"{exc}\n\nStarting with an empty configuration. "
                "Your next change will replace the file."
            )

        # If autostart is already enabled, keep its Exec= line pointing at
        # this copy of the app (matters when the bundle folder was moved).
        try:
            if autostart.refresh():
                log.info(
                    "Autostart entry updated to this app location: %s",
                    autostart.autostart_path(),
                )
        except OSError as exc:
            log.warning("Could not refresh autostart entry: %s", exc)

        self.settings = open_cinnamon_settings()
        self._extensions = discover_extensions()
        self._enabled = set(get_enabled_extensions(self.settings))

        # ---- widgets -----------------------------------------------------
        self._build_headerbar()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.get_style_context().add_class("outer")
        self.add(outer)

        outer.pack_start(self._build_info_bar(), False, False, 0)
        outer.pack_start(self._build_card(), True, True, 0)
        outer.pack_start(self._build_footer(), False, False, 0)

        self._build_matrix()
        self._build_tray()
        self._refresh_states()

        self.connect("delete-event", self._on_delete_event)

    # ------------------------------------------------------------------ build
    def _build_headerbar(self) -> None:
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_NAME)
        header.set_subtitle("Choose which Cinnamon extensions stay on for each power profile")

        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh.set_tooltip_text("Rescan installed extensions and current state")
        refresh.connect("clicked", self._on_refresh_clicked)
        header.pack_end(refresh)

        menu = Gtk.Menu()
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", lambda *_: self.app.quit_app())
        menu.append(quit_item)
        menu.show_all()

        menu_button = Gtk.MenuButton()
        menu_button.set_image(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu_button.set_popup(menu)
        menu_button.set_tooltip_text("Menu")
        header.pack_end(menu_button)

        self.set_titlebar(header)

    def _build_info_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        bar.get_style_context().add_class("info-bar")

        self._info_icon = Gtk.Image.new_from_icon_name(
            FALLBACK_PROFILE_ICON, Gtk.IconSize.LARGE_TOOLBAR
        )
        self._info_icon.set_valign(Gtk.Align.CENTER)
        bar.pack_start(self._info_icon, False, False, 0)

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        caption = Gtk.Label(label="ACTIVE POWER PROFILE", xalign=0.0)
        caption.get_style_context().add_class("info-caption")
        self._info_title = Gtk.Label(label="Unavailable", xalign=0.0)
        self._info_title.get_style_context().add_class("info-profile")
        texts.pack_start(caption, False, False, 0)
        texts.pack_start(self._info_title, False, False, 0)
        bar.pack_start(texts, False, False, 0)

        self._info_rule = Gtk.Label(label="", xalign=1.0, yalign=0.5)
        self._info_rule.get_style_context().add_class("info-rule")
        self._info_rule.set_line_wrap(True)
        self._info_rule.set_justify(Gtk.Justification.RIGHT)
        self._info_rule.set_max_width_chars(38)
        bar.pack_end(self._info_rule, True, True, 0)
        return bar

    def _build_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("card")

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.NONE)
        scroller.set_vexpand(True)
        scroller.set_min_content_height(260)

        self._grid = Gtk.Grid()
        self._grid.set_hexpand(True)
        self._grid.set_valign(Gtk.Align.START)
        scroller.add(self._grid)
        card.pack_start(scroller, True, True, 0)
        return card

    def _build_footer(self) -> Gtk.Widget:
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        self._status_label = Gtk.Label(label="Ready.", xalign=0.0)
        self._status_label.get_style_context().add_class("status")
        self._status_label.set_line_wrap(True)
        self._status_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._status_label.set_max_width_chars(100)
        footer.pack_start(self._status_label, False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

        autostart_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        autostart_label = Gtk.Label(label="Start automatically at login")
        self._autostart_switch = Gtk.Switch()
        self._autostart_switch.set_valign(Gtk.Align.CENTER)
        self._autostart_switch.set_tooltip_text(
            "When on, creates "
            f"{autostart.autostart_path()} so the app starts hidden at login "
            "(in the system tray if its icon is shown, otherwise in the "
            "background). The entry also appears in Startup Applications, "
            "where you can change its startup delay. Turning it off removes "
            "that file."
        )
        self._autostart_switch.get_accessible().set_name(
            "Start automatically at login"
        )
        autostart_label.set_tooltip_text(self._autostart_switch.get_tooltip_text())
        self._updating_autostart = True
        try:
            self._autostart_switch.set_active(autostart.is_enabled())
        finally:
            self._updating_autostart = False
        self._autostart_switch.connect(
            "notify::active", self._on_autostart_toggled
        )
        autostart_box.pack_start(autostart_label, False, False, 0)
        autostart_box.pack_start(self._autostart_switch, False, False, 0)
        row.pack_start(autostart_box, False, False, 0)

        hide_tray_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        hide_tray_label = Gtk.Label(label="Hide from system tray")
        self._hide_tray_switch = Gtk.Switch()
        self._hide_tray_switch.set_valign(Gtk.Align.CENTER)
        self._hide_tray_switch.set_tooltip_text(
            "When on, the app stops showing a system tray icon but keeps "
            "running in the background. Closing the window also keeps it "
            "running; launch the app again to open settings, or use Quit in "
            "the header menu to stop it."
        )
        self._hide_tray_switch.get_accessible().set_name("Hide from system tray")
        hide_tray_label.set_tooltip_text(self._hide_tray_switch.get_tooltip_text())
        self._updating_hide_tray = True
        try:
            self._hide_tray_switch.set_active(self.config.hide_tray_icon)
        finally:
            self._updating_hide_tray = False
        self._hide_tray_switch.connect(
            "notify::active", self._on_hide_tray_toggled
        )
        hide_tray_box.pack_start(hide_tray_label, False, False, 0)
        hide_tray_box.pack_start(self._hide_tray_switch, False, False, 0)
        row.pack_start(hide_tray_box, False, False, 0)

        self._apply_button = Gtk.Button(label="Apply current profile now")
        self._apply_button.get_style_context().add_class("suggested-action")
        self._apply_button.connect("clicked", lambda *_: self._on_apply_clicked())
        row.pack_end(self._apply_button, False, False, 0)

        footer.pack_start(row, False, False, 0)
        return footer

    # ---------------------------------------------------------------- matrix
    def _build_matrix(self) -> None:
        for child in self._grid.get_children():
            self._grid.remove(child)
        self._header_cells.clear()
        self._check_buttons.clear()
        self._column_profiles = list(self._profiles)

        # Top-left corner cell.
        corner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        corner.get_style_context().add_class("header-cell")
        corner.get_style_context().add_class("header-cell-left")
        corner.set_hexpand(True)
        corner_title = Gtk.Label(label="EXTENSION", xalign=0.0)
        corner_title.get_style_context().add_class("corner-label")
        corner_hint = Gtk.Label(label="Ticked = kept enabled on that profile", xalign=0.0)
        corner_hint.get_style_context().add_class("corner-hint")
        corner_hint.set_line_wrap(True)
        corner.pack_start(corner_title, False, False, 0)
        corner.pack_start(corner_hint, False, False, 0)
        self._grid.attach(corner, 0, 0, 1, 1)

        for column, profile in enumerate(self._column_profiles, start=1):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            cell.get_style_context().add_class("header-cell")
            cell.set_size_request(170, -1)
            self._header_cells[profile] = cell
            self._grid.attach(cell, column, 0, 1, 1)
            self._fill_header_cell(profile)

        columns = len(self._column_profiles) + 1
        grid_row = 1
        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self._grid.attach(separator, 0, grid_row, columns, 1)
        grid_row += 1

        if not self._extensions:
            empty = Gtk.Label(label="No Cinnamon extensions are installed.")
            empty.get_style_context().add_class("empty-label")
            self._grid.attach(empty, 0, grid_row, columns, 1)
        else:
            for index, ext in enumerate(self._extensions):
                if index > 0:
                    line = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                    self._grid.attach(line, 0, grid_row, columns, 1)
                    grid_row += 1

                text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                text_box.get_style_context().add_class("row-cell-left")
                text_box.set_hexpand(True)
                text_box.set_valign(Gtk.Align.CENTER)

                tooltip = ext.description or ext.name
                name_label = Gtk.Label(label=ext.name, xalign=0.0)
                name_label.get_style_context().add_class("ext-name")
                name_label.set_ellipsize(Pango.EllipsizeMode.END)
                name_label.set_tooltip_text(tooltip)
                uuid_label = Gtk.Label(label=ext.uuid, xalign=0.0)
                uuid_label.get_style_context().add_class("ext-uuid")
                uuid_label.set_ellipsize(Pango.EllipsizeMode.END)
                uuid_label.set_tooltip_text(ext.uuid)
                text_box.pack_start(name_label, False, False, 0)
                text_box.pack_start(uuid_label, False, False, 0)
                self._grid.attach(text_box, 0, grid_row, 1, 1)

                for column, profile in enumerate(self._column_profiles, start=1):
                    holder = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
                    holder.get_style_context().add_class("row-cell")
                    check = Gtk.CheckButton()
                    check.set_halign(Gtk.Align.CENTER)
                    check.set_valign(Gtk.Align.CENTER)
                    check.set_tooltip_text(f"{ext.name} — {profile_label(profile)}")
                    check.get_accessible().set_name(
                        f"{ext.name} for {profile_label(profile)}"
                    )
                    check.connect(
                        "toggled", self._on_cell_toggled, profile, ext.uuid
                    )
                    self._check_buttons[(profile, ext.uuid)] = check
                    holder.pack_start(check, True, True, 0)
                    self._grid.attach(holder, column, grid_row, 1, 1)

                grid_row += 1

        self._grid.show_all()

    def _fill_header_cell(self, profile: str) -> None:
        cell = self._header_cells[profile]
        for child in cell.get_children():
            cell.remove(child)

        active = profile == self._active_profile
        managed = self.config.is_managed(profile)
        context = cell.get_style_context()
        if active:
            context.add_class("header-active")
        else:
            context.remove_class("header-active")

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        title_row.set_halign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(profile_icon(profile), Gtk.IconSize.BUTTON)
        name = Gtk.Label(label=profile_label(profile))
        name.get_style_context().add_class("profile-name")
        title_row.pack_start(icon, False, False, 0)
        title_row.pack_start(name, False, False, 0)
        cell.pack_start(title_row, False, False, 0)

        state_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        state_row.set_halign(Gtk.Align.CENTER)
        if active:
            badge = Gtk.Label(label="ACTIVE")
            badge.get_style_context().add_class("badge")
            state_row.pack_start(badge, False, False, 0)
            state_text = "Applies on switch" if managed else "No rule yet"
        else:
            state_text = "Rule saved" if managed else "Not configured"
        state_label = Gtk.Label(label=state_text)
        state_label.get_style_context().add_class("state-label")
        state_row.pack_start(state_label, False, False, 0)
        cell.pack_start(state_row, False, False, 0)

        if managed:
            clear_button = Gtk.Button(label="Clear rule")
            clear_button.get_style_context().add_class("clear-button")
            clear_button.set_halign(Gtk.Align.CENTER)
            clear_button.set_tooltip_text(
                f"Stop managing extensions for {profile_label(profile)}. "
                "Currently enabled extensions are left as they are."
            )
            clear_button.connect("clicked", lambda *_: self._on_clear_rule(profile))
            cell.pack_start(clear_button, False, False, 0)

        cell.show_all()

    # ---------------------------------------------------------------- status
    def _set_status(self, text: str, error: bool = False) -> None:
        context = self._status_label.get_style_context()
        if error:
            context.add_class("status-error")
        else:
            context.remove_class("status-error")
        self._status_label.set_text(text)

    def _show_error(self, title: str, detail: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    # ---------------------------------------------------------------- tray
    def _build_tray(self) -> None:
        if self.config.hide_tray_icon or self._indicator is not None:
            return
        if AppIndicator is None:
            log.info("Ayatana AppIndicator is not available; running without tray icon")
            return
        try:
            indicator = AppIndicator.Indicator.new(
                APP_ID,
                profile_icon(self._active_profile),
                AppIndicator.IndicatorCategory.SYSTEM_SERVICES,
            )
            indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            indicator.set_title(APP_NAME)

            menu = Gtk.Menu()
            self._tray_header = Gtk.MenuItem(label="Active profile: …")
            self._tray_header.set_sensitive(False)
            menu.append(self._tray_header)

            open_item = Gtk.MenuItem(label="Open settings")
            open_item.connect("activate", lambda *_: self.bring_to_front())
            menu.append(open_item)

            self._tray_apply = Gtk.MenuItem(label="Apply current profile now")
            self._tray_apply.connect("activate", lambda *_: self._on_apply_clicked())
            menu.append(self._tray_apply)

            menu.append(Gtk.SeparatorMenuItem())
            quit_item = Gtk.MenuItem(label="Quit")
            quit_item.connect("activate", lambda *_: self.app.quit_app())
            menu.append(quit_item)
            menu.show_all()

            indicator.set_menu(menu)
            self._indicator = indicator
            self._tray_menu = menu
        except Exception:  # pragma: no cover - depends on desktop environment
            log.exception("Could not create tray icon; continuing without it")
            self._indicator = None

    def attach_watcher(self, watcher: PowerProfileWatcher) -> None:
        self._watcher = watcher

    def has_tray_icon(self) -> bool:
        return self._indicator is not None

    def _remove_tray(self) -> None:
        if self._indicator is not None:
            try:
                self._indicator.set_status(AppIndicator.IndicatorStatus.PASSIVE)
            except Exception:  # pragma: no cover
                pass
        self._indicator = None
        self._tray_header = None
        self._tray_apply = None
        self._tray_menu = None

    def _apply_tray_setting(self) -> None:
        if self.config.hide_tray_icon:
            # Keep the indicator and its menu alive and only switch it to
            # PASSIVE. Destroying/unexporting it here leaves Cinnamon's status
            # icon watcher with a stale, unresponsive tray icon until the
            # process exits.
            if self._indicator is not None:
                try:
                    self._indicator.set_status(AppIndicator.IndicatorStatus.PASSIVE)
                except Exception:  # pragma: no cover
                    log.exception("Failed to hide tray icon")
        else:
            if self._indicator is None:
                self._build_tray()
            if self._indicator is not None:
                try:
                    self._indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
                except Exception:  # pragma: no cover
                    log.exception("Failed to show tray icon")
            self._update_tray()

    def bring_to_front(self) -> None:
        self.show_all()
        self.deiconify()
        self.present()

    # ------------------------------------------------------ state -> widgets
    def _refresh_states(self) -> None:
        """Update headers, info bar, checkboxes and tray to reflect state."""
        if self._profiles != self._column_profiles:
            self._build_matrix()

        for profile in self._column_profiles:
            self._fill_header_cell(profile)

        self._refresh_checkbox_states()
        self._update_info_bar()
        self._update_tray()
        self._apply_button.set_sensitive(self._active_profile is not None)

    def _refresh_checkbox_states(self) -> None:
        self._updating_checks = True
        try:
            for profile in self._column_profiles:
                rule = self.config.rule_for(profile)
                selection = set(rule) if rule is not None else self._enabled
                for ext in self._extensions:
                    check = self._check_buttons.get((profile, ext.uuid))
                    if check is None:
                        continue
                    want = ext.uuid in selection
                    if check.get_active() != want:
                        check.set_active(want)
        finally:
            self._updating_checks = False

    def _update_info_bar(self) -> None:
        active = self._active_profile
        if active is None:
            self._info_icon.set_from_icon_name(FALLBACK_PROFILE_ICON, Gtk.IconSize.LARGE_TOOLBAR)
            self._info_title.set_text("Unavailable")
            self._info_rule.set_text("power-profiles-daemon is not responding")
            return

        self._info_icon.set_from_icon_name(profile_icon(active), Gtk.IconSize.LARGE_TOOLBAR)
        self._info_title.set_text(profile_label(active))
        rule = self.config.rule_for(active)
        if rule is None:
            self._info_rule.set_text("No rule for this profile yet")
        else:
            rule_set = set(rule)
            enabled_count = sum(1 for ext in self._extensions if ext.uuid in rule_set)
            self._info_rule.set_text(
                f"Rule: {enabled_count} of {len(self._extensions)} extensions kept on"
            )

    def _update_tray(self) -> None:
        if self._indicator is None:
            return
        active = self._active_profile
        try:
            if active is None:
                self._indicator.set_icon_full(FALLBACK_PROFILE_ICON, "Power profile unavailable")
                self._tray_header.set_label("Power profile service unavailable")
                self._tray_apply.set_sensitive(False)
            else:
                label = profile_label(active)
                self._indicator.set_icon_full(profile_icon(active), f"Power profile: {label}")
                self._tray_header.set_label(f"Active profile: {label}")
                self._tray_apply.set_sensitive(self.config.is_managed(active))
        except Exception:  # pragma: no cover - tray host specific
            log.exception("Failed to update tray icon")

    # ------------------------------------------------------------- handlers
    def on_power_state(self, state: PowerState) -> None:
        """Called by the watcher on the initial state and on every change."""
        previous = self._active_profile
        self._active_profile = state.profile

        profiles = list(state.profiles) or list(PROFILES)
        if state.profile and state.profile not in profiles:
            profiles = order_profiles(profiles + [state.profile])
        self._profiles = profiles

        if state.profile is None:
            log.warning("Power profile service is not available")
            self._set_status(
                "Power profile service is not available. Waiting for it to come back…",
                error=True,
            )
            self._refresh_states()
            return

        label = profile_label(state.profile)
        if is_profile_change(previous, state.profile):
            log.info("Active power profile: %s -> %s", previous, state.profile)
            if self.config.is_managed(state.profile):
                self._apply_profile(state.profile, announce=True)
            else:
                self._set_status(
                    f"Power profile changed to {label}. No rule configured for it — "
                    "extensions were left unchanged."
                )
        elif previous is None:
            # First known profile (startup or service recovery): baseline only.
            log.info("Active power profile: %s (baseline, nothing changed)", state.profile)
            if self.config.is_managed(state.profile):
                self._set_status(
                    f"Power profile is {label}. Nothing was changed at startup — "
                    "click 'Apply current profile now' or switch profiles to apply its rule."
                )
            else:
                self._set_status(
                    f"Power profile is {label}. No rule configured for it — "
                    "extensions were left unchanged."
                )

        self._refresh_states()

    def _apply_profile(self, profile: str, announce: bool = True) -> tuple[str, bool]:
        """Apply the stored rule for ``profile``.

        Returns ``(message, is_error)``. Updates the status line itself only
        when ``announce`` is true, so callers can prepend their own context.
        """
        rule = self.config.rule_for(profile)
        label = profile_label(profile)
        if rule is None:
            message = (
                f"{label} has no rule yet — tick extensions in its column to "
                "create one. Nothing was changed."
            )
            if announce:
                self._set_status(message)
            return message, False

        installed = [ext.uuid for ext in self._extensions]
        try:
            result = apply_selection(self.settings, rule, installed)
        except (GLib.Error, RuntimeError) as exc:
            log.exception("Could not apply rule for %s", profile)
            message = f"Could not apply the {label} rule: {exc}"
            if announce:
                self._set_status(message, error=True)
            return message, True

        self._enabled = set(result.after)
        if not result.changed:
            message = f"{label}: extensions already match your rule."
            if announce:
                self._set_status(message)
            return message, False

        names = {ext.uuid: ext.name for ext in self._extensions}
        parts: list[str] = []
        if result.enabled:
            parts.append("turned on " + ", ".join(names.get(u, u) for u in result.enabled))
        if result.disabled:
            parts.append("turned off " + ", ".join(names.get(u, u) for u in result.disabled))
        message = f"{label}: " + "; ".join(parts) + "."
        log.info("%s", message)
        if announce:
            self._set_status(message)
        return message, False

    def _on_cell_toggled(self, check: Gtk.CheckButton, profile: str, uuid: str) -> None:
        if self._updating_checks:
            return

        previous_rule = self.config.rule_for(profile)
        created = previous_rule is None
        if created:
            # First change for an unmanaged profile: start from the live state
            # so only the clicked extension differs from what is enabled now.
            base = {ext.uuid for ext in self._extensions if ext.uuid in self._enabled}
        else:
            base = set(previous_rule)

        if check.get_active():
            base.add(uuid)
        else:
            base.discard(uuid)

        installed_uuids = {ext.uuid for ext in self._extensions}
        ordered = [ext.uuid for ext in self._extensions if ext.uuid in base]
        ordered += [
            u
            for u in (previous_rule or [])
            if u not in installed_uuids and u in base
        ]

        self.config.set_rule(profile, ordered)
        try:
            self.config.save()
        except OSError as exc:
            log.exception("Could not save configuration")
            if created:
                self.config.clear_rule(profile)
            else:
                self.config.set_rule(profile, previous_rule or [])
            self._show_error(
                "Could not save configuration",
                f"{self.config.path}: {exc}",
            )
            self._refresh_states()
            return

        label = profile_label(profile)
        log.info("Saved rule for %s: %s", profile, ordered)
        prefix = f"Created rule for {label}. " if created else f"Saved rule for {label}. "
        if profile == self._active_profile:
            self._set_status(
                prefix
                + "Click 'Apply current profile now' or switch power profiles to apply it."
            )
        else:
            self._set_status(
                prefix + "It will be applied when that profile becomes active."
            )

        self._refresh_states()

    def _on_clear_rule(self, profile: str) -> None:
        previous_rule = self.config.rule_for(profile)
        if previous_rule is None:
            return
        self.config.clear_rule(profile)
        try:
            self.config.save()
        except OSError as exc:
            self.config.set_rule(profile, previous_rule)
            self._show_error(
                "Could not save configuration",
                f"{self.config.path}: {exc}",
            )
            self._refresh_states()
            return

        label = profile_label(profile)
        log.info("Cleared rule for %s", profile)
        self._set_status(
            f"Cleared rule for {label}. Extensions currently on stay as they are; "
            "this profile will no longer change them."
        )
        self._refresh_states()

    def _on_apply_clicked(self) -> None:
        if self._active_profile is None:
            self._set_status(
                "Power profile service is not available. Nothing was changed.", error=True
            )
            return
        self._apply_profile(self._active_profile, announce=True)
        self._refresh_states()

    def _on_refresh_clicked(self, *_args) -> None:
        self._extensions = discover_extensions()
        self._enabled = set(get_enabled_extensions(self.settings))
        self._build_matrix()
        installed = {ext.uuid for ext in self._extensions}
        on_count = len(installed & self._enabled)
        self._set_status(
            f"Refreshed: {len(self._extensions)} extensions installed, "
            f"{on_count} currently enabled."
        )
        self._refresh_states()

    def _on_autostart_toggled(self, switch: Gtk.Switch, *_args) -> None:
        if self._updating_autostart:
            return
        want = switch.get_active()
        path = autostart.autostart_path()
        try:
            autostart.set_enabled(want)
        except OSError as exc:
            log.exception("Could not update autostart entry")
            self._show_error("Could not update autostart", f"{path}: {exc}")
            self._updating_autostart = True
            try:
                switch.set_active(not want)
            finally:
                self._updating_autostart = False
            return

        if want:
            self._set_status(f"Autostart enabled: created {path}")
        else:
            self._set_status(f"Autostart disabled: removed {path}")

    def _on_hide_tray_toggled(self, switch: Gtk.Switch, *_args) -> None:
        if self._updating_hide_tray:
            return
        want = switch.get_active()
        previous = self.config.hide_tray_icon
        if want == previous:
            return
        self.config.hide_tray_icon = want
        try:
            self.config.save()
        except OSError as exc:
            self.config.hide_tray_icon = previous
            log.exception("Could not save configuration")
            self._show_error(
                "Could not save configuration",
                f"{self.config.path}: {exc}",
            )
            self._updating_hide_tray = True
            try:
                switch.set_active(previous)
            finally:
                self._updating_hide_tray = False
            return

        log.info("Hide from system tray set to %s", want)
        self._apply_tray_setting()
        if want:
            self._set_status(
                "Tray icon hidden. The app keeps running in the background; "
                "launch it again to open settings."
            )
        elif self._indicator is not None:
            self._set_status("Tray icon shown.")
        else:
            self._set_status(
                "Tray icon unavailable: Ayatana AppIndicator is not installed."
            )

    def _on_delete_event(self, *_args) -> bool:
        # Always keep running in the background, even when the tray icon is
        # hidden. Quit is available from the header bar menu (and tray menu
        # when shown). Launching the app again brings the window back.
        self.hide()
        return True

    def stop(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        self._remove_tray()


class PowerExtensionsApplication(Gtk.Application):
    def __init__(self, config_path: Path, start_hidden: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self._config_path = config_path
        self._start_hidden = start_hidden
        self.main_window: MainWindow | None = None
        self._bus = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        install_css()
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as exc:
            log.warning("System D-Bus is not available: %s", exc.message)
            self._bus = None

    def do_activate(self) -> None:
        if self.main_window is None:
            try:
                window = MainWindow(self, self._config_path)
            except Exception as exc:
                # Never leave an invisible process behind if startup fails.
                log.exception("Could not start %s", APP_NAME)
                self._fatal_error(str(exc))
                self.quit()
                return
            watcher = PowerProfileWatcher(self._bus, window.on_power_state)
            window.attach_watcher(watcher)
            self.main_window = window
            if self._start_hidden and (
                window.has_tray_icon() or window.config.hide_tray_icon
            ):
                # Autostart / --hidden: stay hidden with the main window never
                # shown. The tray icon (if enabled) or a manual launch brings
                # it up.
                if window.has_tray_icon():
                    log.info("Started hidden in the system tray")
                else:
                    log.info("Started hidden in the background (tray icon disabled)")
            else:
                if self._start_hidden:
                    log.warning("Tray icon unavailable; showing the main window")
                window.show_all()
                window.present()
            if window.startup_warning:
                GLib.idle_add(self._show_startup_warning)
            watcher.start()
            return

        self.main_window.bring_to_front()

    def _fatal_error(self, detail: str) -> None:
        dialog = Gtk.MessageDialog(
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=f"{APP_NAME} could not start",
        )
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    def _show_startup_warning(self) -> bool:
        if self.main_window is not None and self.main_window.startup_warning:
            self.main_window._show_error("Configuration problem", self.main_window.startup_warning)
        return GLib.SOURCE_REMOVE

    def quit_app(self) -> None:
        if self.main_window is not None:
            self.main_window.stop()
        self.quit()

    def do_shutdown(self) -> None:
        if self.main_window is not None:
            self.main_window.stop()
        Gtk.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="power-extensions",
        description="Choose which Cinnamon extensions stay on for each power profile.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to the configuration file (default: config.json in the project folder).",
    )
    parser.add_argument(
        "--hidden",
        action="store_true",
        help="Start in the system tray without showing the main window.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging.")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    GLib.set_prgname("power-extensions")
    GLib.set_application_name(APP_NAME)
    Gtk.Window.set_default_icon_name("power-profile-balanced-symbolic")

    config_path = args.config if args.config is not None else default_config_path()
    app = PowerExtensionsApplication(config_path, start_hidden=args.hidden)
    return app.run([sys.argv[0]])
