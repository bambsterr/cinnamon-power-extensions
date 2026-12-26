# Power Profile Extensions

A small Python/GTK 3 tray app for Cinnamon that lets you choose **which Cinnamon
extensions stay enabled on each power profile** (`power-saver`, `balanced`,
`performance`).

![Screenshot](docs/screenshot.png)

## Project status

- **Not maintained:** I have no intention of maintaining this repository. If you do not wish to use AI-generated code, feel free to take the idea and make your own version. Otherwise, you can just fork the repo.

The app watches `power-profiles-daemon` over D-Bus and applies your rule
only when the power profile actually changes, or when you click **Apply
current profile now**. Starting the app never turns anything on or off, and
editing checkboxes only saves the rule. Rules are set per profile; a profile
with no rule is left completely alone.

## Running

```bash
cd power-extensions
./power-extensions.py
```

or

```bash
python3 power-extensions.py
```

Optional flags:

| Flag | Meaning |
| --- | --- |
| `--config PATH` | Use a different configuration file (default: `config.json` next to the app). |
| `--hidden` | Start with the main window hidden (in the system tray, or in the background if the tray icon is hidden; used by the autostart entry). |
| `-v`, `--verbose` | Enable debug logging on stderr. |

A second launch while the app is already running just brings the existing
window to the front. If the app was started with `--hidden` (for example by
autostart), launching it manually shows the window.

## Using the window

- The grid has one column per power profile and one row per installed
  extension. A tick means "keep this extension enabled on this profile".
- **Active profile column** is highlighted with an `ACTIVE` badge.
  - If it has a rule, ticking/unticking only updates the saved rule; the
    status line reminds you to apply it.
  - If it has no rule yet (`No rule yet`), the checkboxes show what is
    enabled right now. Your first tick/untick creates a rule from that state
    and saves it.
- **Inactive profile columns** save your changes as a rule for that profile.
- **Nothing is applied while you edit.** A rule is only applied when the
  power profile changes from one profile to another, or when you click
  **Apply current profile now**.
- **At startup** the app only reads the current profile and leaves every
  extension exactly as it is. There is no automatic apply on launch, and the
  first profile reported by the daemon (also after a daemon restart) is
  treated as a baseline, not a change.
- **Clear rule** stops managing extensions for that profile. Extensions that
  are currently enabled stay as they are.
- **Apply current profile now** applies the active profile's saved rule on
  demand.
- The **refresh** button in the header rescans installed extensions and the
  current enabled list (use it after installing a new extension).
- **Hide from system tray** (toggle switch) removes the tray icon while
  keeping the app running in the background (it still watches power profiles
  and applies rules). Closing the window keeps it running in the background
  too, whether or not the tray icon is shown. Launch the app again to reopen
  the settings window, or use **Quit** in the header `⋮` menu to stop it.
- **Start automatically at login** (toggle switch) creates
  `~/.config/autostart/power-extensions.desktop` when switched on and removes
  it when switched off. It is off by default and nothing is written there
  until you turn it on. The entry launches the app with `--hidden`, so at
  login the app starts hidden with the main window hidden (not shown or
  minimized): in the system tray if its icon is shown, or silently in the
  background if **Hide from system tray** is on. The settings window only
  appears when you choose **Open settings** from the tray menu, or when you
  launch the app manually. The entry appears in Cinnamon's **Startup
  Applications** settings, where you can change its startup delay (default 5
  seconds, stored as `X-GNOME-Autostart-Delay`). The entry stores the absolute
  path of the app at that moment; if you move the app folder while autostart
  is enabled, launch the app once from its new location and it rewrites the
  entry to the new path (keeping your delay), so later logins keep working
  (turning the switch on after moving also writes the new path).
- Closing the window hides it and the app keeps running in the background;
  the tray menu (when shown) has *Open settings*, *Apply current profile now*
  and *Quit*. The `⋮` menu in the header also has *Quit* (needed when no tray
  icon is shown). If the tray icon cannot be created and **Hide from system
  tray** is off, `--hidden` falls back to showing the window so the app stays
  reachable.

Switching the power profile itself is done with your normal Cinnamon power
applet / `powerprofilesctl`. The app only reads the active profile and
changes extensions.

## How rules are applied

For a profile with a rule, the app rewrites Cinnamon's
`org.cinnamon enabled-extensions` setting so that:

- extensions in the rule are enabled,
- installed extensions that are **not** in the rule are disabled,
- entries for UUIDs that are not currently installed (stale entries left by
  other tools or temporarily removed extensions) are preserved untouched.

The write happens in one `set_strv` call, only when something actually
changes, and is flushed immediately. It is triggered only by a power-profile
transition (for example `performance` → `power-saver`) or by the **Apply
current profile now** button. The app never writes anything to Cinnamon's
settings at startup and never writes while you are editing checkboxes.

Everything else is read-only: the app reads `metadata.json` files from the
Cinnamon extension folders, the active profile from
`org.freedesktop.UPower.PowerProfiles`, and `enabled-extensions` from
GSettings.

## Configuration file

Stored by default in `config.json` in this folder (written atomically):

```json
{
  "version": 1,
  "profiles": {
    "power-saver": [
      "cinnamon-screenshot@hilyxx",
      "gTile@shuairan",
      "RoundedCorners@klangman"
    ],
    "performance": [
      "BlurCinnamon@klangman",
      "CinnamonBurnMyWindows@klangman",
      "compiz-windows-effect@hermes83.github.com",
      "RoundedCorners@klangman",
      "Desktop-Cube-Reloaded@klangman",
      "RearrangeWorkspaces@klangman",
      "cinnamon-screenshot@hilyxx",
      "gTile@shuairan"
    ]
  },
  "hide_tray_icon": false
}
```

- `"hide_tray_icon"` is `false` by default; set it to `true` (or turn on
  **Hide from system tray**) to run without a tray icon while the app keeps
  running in the background.
- `"balanced"` is absent above, so the `balanced` profile is unmanaged: no
  extensions are changed when it becomes active.
- An empty list (`"balanced": []`) is a real rule meaning "disable all
  installed extensions on this profile".
- If the file is corrupt, the app shows a warning and starts with an empty
  configuration; your next change replaces the file.

## Requirements

Tested on Linux Mint 22.3 with Cinnamon 6.6.9 (X11). This app targets the
Cinnamon desktop.

- Python 3.10+ (3.12 tested)
- PyGObject with GTK 3 (`python3-gi`, `gir1.2-gtk-3.0`)
- `gir1.2-ayatana-appindicator3-0.1` for the tray icon (the app still works
  without it; just no tray icon)
- `power-profiles-daemon` (for the three power profiles)
- Cinnamon (`org.cinnamon` GSettings schema and extensions)

On Debian / Ubuntu / Linux Mint:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 \
  gir1.2-ayatana-appindicator3-0.1 power-profiles-daemon
```

## Bundle layout

```
power-extensions.py      executable launcher (run this)
powerext/
  __init__.py            package metadata
  config.py              rules, profile names/icons, atomic JSON storage
  core.py                extension discovery, rule application, D-Bus profile watcher
  autostart.py           optional ~/.config/autostart entry
  ui.py                  GTK 3 window, tray icon, application wiring
docs/screenshot.png      screenshot of the app
README.md                this file
LICENSE                  GPL v3 license
.gitignore               ignores local config.json and Python caches
config.json              saved per-profile rules and settings (created on first change if absent)
```

The `power-extensions/` folder is self-contained: it can be copied anywhere
or archived into a tarball and run from the extracted folder with
`./power-extensions.py`.

This app is standalone. Don't run it alongside another script that reacts to
power-profile changes and edits Cinnamon extensions; they would fight over
which extensions should be on.

## Removing

- Turn off **Start automatically at login** (or delete
  `~/.config/autostart/power-extensions.desktop`) to stop autostart.
- Re-enable any extensions you want in Cinnamon's Extensions settings, then
  delete the `power-extensions/` folder.

## License

GPL v3 — see [LICENSE](LICENSE). Copyright (c) 2026 bambsterr.
