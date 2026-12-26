# Power Profile Extensions

Hey, I'm **bambi**. Welcome to my little corner of GitHub.

Icebreaker: I vibe coded this app with AI, and bambi has no intention of maintaining this repo. Cool, now we know each other.

Power Profile Extensions is a small Python/GTK 3 tray app for Cinnamon. It lets you pick **which Cinnamon extensions stay enabled on each power profile** (`power-saver`, `balanced`, `performance`), so your desktop can look fancy on wall power and chill out when the battery is running the show.

![Screenshot](docs/screenshot.png)

## Project status (the honest version)

- **Vibe coded:** yes, I built this with AI assistance. The code works and I'm not hiding how it was made.
- **Not maintained:** bambi has no intention of maintaining this repo. Consider it a finished little thing that I'm tossing into the world as-is.
- **Your move:** if you'd rather not use AI-generated code, take the idea and make your own version from scratch. If you don't mind it, just fork the repo and go wild. I won't be offended either way.

## What I do

I watch `power-profiles-daemon` over D-Bus and apply your rule only when the power profile actually changes, or when you click **Apply current profile now**. Opening me never turns anything on or off, and ticking checkboxes only saves your rules. If a profile has no rule, I mind my own business there.

## Running me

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
| `-v`, `--verbose` | Enable debug logging on stderr. |

Launch me a second time while I'm already running and I'll just bring my existing window to the front. No duplicate bambis.

## How to use my window

- I show one column per power profile and one row per installed extension. A tick means "keep this extension enabled on this profile".
- The **active profile column** is highlighted with an `ACTIVE` badge.
  - If it has a rule, ticking or unticking only updates the saved rule; my status line will remind you to apply it.
  - If it has no rule yet (`No rule yet`), the checkboxes show what is enabled right now. Your first tick/untick creates a rule from that state and saves it.
- **Inactive profile columns** save your changes as a rule for that profile.
- **I apply nothing while you edit.** A rule is only applied when the power profile changes from one profile to another, or when you click **Apply current profile now**.
- **At startup** I only read the current profile and leave every extension exactly as it is. There is no automatic apply on launch, and the first profile reported by the daemon (also after a daemon restart) is treated as a baseline, not a change.
- **Clear rule** means I stop managing extensions for that profile. Whatever is enabled right now stays enabled.
- **Apply current profile now** applies the active profile's saved rule on demand.
- The **refresh** button in the header rescans installed extensions and the current enabled list. Handy after installing a new extension.
- **Start automatically at login** creates `~/.config/autostart/power-extensions.desktop` when ticked and removes it when unticked. It is unticked by default and I write nothing there until you tick it. The entry stores the app's absolute path at that moment; if you move the app folder while autostart is enabled, launch me once from the new location and I'll rewrite the entry to the new path, so later logins keep working (ticking the box after moving also writes the new path).
- Closing the window hides me in the system tray. My tray menu has *Open settings*, *Apply current profile now* and *Quit*, and the `⋮` menu in the header also has *Quit* (needed if there's no tray icon around).

Switching the power profile itself is not my job — that's your Cinnamon power applet or `powerprofilesctl`. I only read the active profile and adjust the extensions.

## How I apply a rule

For a profile with a rule, I rewrite Cinnamon's `org.cinnamon enabled-extensions` setting so that:

- extensions in the rule are enabled,
- installed extensions that are **not** in the rule are disabled,
- entries for UUIDs that are not currently installed (stale entries left by other tools or temporarily removed extensions) are preserved untouched.

I write in one `set_strv` call, only when something actually changes, and flush it immediately. I only do this on a power-profile transition (for example `performance` → `power-saver`) or when you press **Apply current profile now**. I never write to Cinnamon's settings at startup, and never while you're editing checkboxes.

Everything else is read-only: I read `metadata.json` files from the Cinnamon extension folders, the active profile from `org.freedesktop.UPower.PowerProfiles`, and `enabled-extensions` from GSettings.

## My config file (`config.json`)

Stored by default in `config.json` in this folder, written atomically:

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
  }
}
```

- `"balanced"` is absent above, so the `balanced` profile is unmanaged: I change no extensions when it becomes active.
- An empty list (`"balanced": []`) is a real rule meaning "disable all installed extensions on this profile".
- If the file is corrupt, I show a warning and start with an empty configuration; your next change replaces the file.

## What I need

Tested on Linux Mint 22.3 with Cinnamon 6.6.9 (X11). I'm a Cinnamon desktop app at heart.

- Python 3.10+ (3.12 tested)
- PyGObject with GTK 3 (`python3-gi`, `gir1.2-gtk-3.0`)
- `gir1.2-ayatana-appindicator3-0.1` for the tray icon (I still work without it; just no tray icon)
- `power-profiles-daemon` (for the three power profiles)
- Cinnamon (`org.cinnamon` GSettings schema and extensions)

On Debian / Ubuntu / Linux Mint:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 \
  gir1.2-ayatana-appindicator3-0.1 power-profiles-daemon
```

## What's in the box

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
LICENSE                  MIT license
.gitignore               ignores local config.json and Python caches
config.json              saved per-profile rules (created on first change if absent)
```

The `power-extensions/` folder is self-contained: copy it anywhere, tar it up, extract it somewhere else, and run it with `./power-extensions.py`.

One small request: don't run me alongside another script that reacts to power-profile changes and edits Cinnamon extensions. We'd fight over which extensions should be on, and I have no intention of maintaining a feud either.

## How to get rid of me

- Untick **Start automatically at login** (or delete `~/.config/autostart/power-extensions.desktop`) to stop autostart.
- Re-enable any extensions you want in Cinnamon's Extensions settings, then delete the `power-extensions/` folder.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 bambsterr. Fork it, remix it, or take the idea and make it yours.

— bambi 🦌
