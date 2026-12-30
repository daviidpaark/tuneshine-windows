# Changelog

All notable changes to the `tuneshine-windows` desktop companion will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.19] - 2026-12-29

### Fixed
- A stop that doesn't reach the hub or display is sent again until it does, and heartbeats pause meanwhile, so a paused track no longer stays on the display.
- Turning off Sync Playback in the dashboard clears the display, as the tray menu already did.
- Changing the address or mode while something plays clears the display left behind.
- Setting a program back to neutral also removes rules that match it under another spelling, such as "Spotify" for "Spotify.exe".
- A clear delay of 0 seconds is no longer shown as 2.0 and overwritten by the next save.

## [0.3.18] - 2026-12-05

### Changed
- **Dashboard UI:** Removed the redundant Save Settings button (relying on live auto-save feedback), made detected-app Allow/Block actions match the active Filter Mode, flattened card chrome with unified emerald focus rings, enabled text selection on track and app IDs, cleared rapid toast timers, and synced filter mode state on dynamic updates.

## [0.3.17] - 2026-12-05

### Fixed
- **Performance:** Matched Windows `get_current_session()` by `app_id` so WinRT event listeners are not detached and re-attached on every poll, cached tray icon images across track changes, paused WebView IPC pushes while minimized, and cancelled stale push-retry timers.

## [0.3.16] - 2026-11-11

### Fixed
- In direct mode, uploads ask the Tuneshine to hold artwork during its scheduled sleep (`showDuringSleep: false`) and show it when sleep ends, instead of lighting the display. In hub mode the hub sends this itself.

## [0.3.15] - 2026-11-09

### Fixed
- Stopping playback is recognised when the hub answers with any success status, not only `200`.
- The background media check is kept as a task and cancelled when the app stops, so it can no longer be collected while running.

### Changed
- The hub address placeholder in the dashboard is a generic example address.
- Updated certifi to 2026.10.23, pycparser to 3.12, setuptools to 84.2.1, anyio to 4.16.0 and pythonnet to 3.2.1 (checked by opening the dashboard's Edge WebView window).

## [0.3.14] - 2026-11-09

### Fixed
- **App Filter Matching:** Blocking or removing one program no longer affects another that only shares part of its name, a publisher prefix or a publisher id. Blocking Plex left Plexamp blocked too, and the same happened with Media Player and Movies & TV, and with Apple Music and Apple TV.
- **Missed Tracks:** A track whose upload failed (hub or device unreachable) is sent again every 15 seconds until it succeeds, instead of staying off the display until the next track.
- **Failed Builds:** `build_exe.py` exits with PyInstaller's error code, the installer stops when the rebuild fails, and the release workflow fails when a release file is missing, so a release can no longer be published without the executable.

## [0.3.13] - 2026-11-06

### Security
- **Dashboard App Buttons:** Program ids reported by other apps are passed to the Allow, Block, Remove and Restore buttons as data attributes instead of inline `onclick` code, so an id containing a quote can no longer run script in the dashboard (it also broke those buttons).
- **Pillow 13:** Updated Pillow to 13.0.0, setuptools to 84.1.0 and certifi to 2026.10.18 for published security fixes.

## [0.3.12] - 2026-11-02

### Changed
- **PyWinRT 4:** Upgraded `winrt-runtime` to 4.1.0 and the `winrt-Windows.*` projection packages to `4!10.0.28000.2957`. The executable build relies on the PyInstaller hook shipped with `winrt-runtime`, which bundles each namespace's `_table.pywinrt`, instead of listing `winrt.*` hidden imports in `build_exe.py`.

### Fixed
- **Unbounded Dependencies:** `requirements.txt` now caps every dependency below its next major version (`<5!0` for the epoch-versioned projection packages), so a plain install can no longer pull an untested major release such as PyWinRT 5.

## [0.3.11] - 2026-10-09

### Changed
- **App Icon:** The tray, executable, and shortcut icon is now the [Lucide](https://lucide.dev) `square-play` icon (ISC), shipped as `icon.svg` and tinted per playback state, replacing the square outline that was drawn in code.

### Fixed
- **Blurry Executable Icon:** `icon.ico` only contained the 16px frame; it now includes every size from 16px to 256px.

## [0.3.10] - 2026-09-30

### Fixed
- **Stale Artwork:** Players such as Spotify update the title before the artwork, and the thumbnail was only read when the title, artist, or album changed, so a new track could keep the previous album's cover. A media-properties event from the playing app now re-reads the thumbnail and pushes it when the artwork changed; events from other apps are ignored.
- **Hub Client Slot:** Hub mode requests (`POST`/`DELETE /image`, `/heartbeat`) now send `?source=windows`, so Tuneshine Hub 0.2.7+ tracks the companion in its own slot and another client stopping no longer clears the PC's display. Direct mode requests are unchanged.
- **Hidden Dashboard Work:** Artwork is no longer base64-encoded for the dashboard while it is hidden in the tray; it is encoded when the dashboard is shown.
- **Config Corruption:** Settings are written to a temporary file and swapped in, so a crash mid-save can no longer corrupt `config.json` and reset app filters. If the swap fails (for example the file is briefly locked), it is retried once and the temporary file is removed. Default lists are also deep-copied per instance.
- **Pinned Dependencies:** CI and release builds now install with `requirements-lock.txt` as constraints, so the released executable is built from the tested versions.

## [0.3.9] - 2026-09-30

### Added
- **Track Names:** Pushes now include `trackName`, so the Hub and device report the current song title.

### Fixed
- **Album Fallback:** A missing album falls back to `Unknown Album` instead of the track title.
- **Non-Square Artwork:** Direct mode center-crops artwork to a square before resizing instead of stretching it.

## [0.3.8] - 2026-09-28

### Fixed
- **Hub Session Recovery:** When the Hub answers a heartbeat with `ignored` (for example after a Hub restart or watchdog timeout), the companion resets its sent state and pushes the current track again instead of leaving the display blank until the next track change.

## [0.3.7] - 2026-09-11

### Fixed
- **WinRT Session Event Registration Leak:** Fixed unbounded listener attachment where transient Python wrapper IDs caused `add_media_properties_changed` and `add_playback_info_changed` to repeatedly attach delegates to Windows COM sessions on every polling scan. Session listeners are now tracked by WinRT session instances with their exact `EventRegistrationToken`s, attached only once, and explicitly unregistered via `remove_media_properties_changed` and `remove_playback_info_changed` when sessions terminate or the app stops.
- **Asyncio Task & Callback Flooding:** Coalesced rapid bursts of WinRT property and playback notifications into a single debounced check (50ms window) and guarded lock evaluation with single-rerun semantics, preventing runaway task queues and 100% CPU thread lockup.
- **WinRT Thumbnail Stream Disposal:** Guaranteed `close()` execution on `DataReader` and `IRandomAccessStreamWithContentType` inside a `try ... finally` block, preventing unmanaged memory and handle retention.
- **Webview JS Callback Leak & Tray Minimization:** Replaced `window.evaluate_js()` with `window.run_js()` to eliminate permanent retention of UUID keys in `window._callbacks`. Suppressed base64 encoding and webview IPC invocations when the dashboard window is hidden in the system tray.
- **Tray Icon Redraw Caching:** Added state caching in `TrayApp.update_state()` to skip rebuilding the PIL Icon image and menu when playback status and tooltip are unchanged.

## [0.3.6] - 2026-09-10

### Changed
- **Operation Mode Labels:** Standardized the dashboard labels to `Tuneshine Hub` and `Direct to Device` so they match the Tuneshine ecosystem terminology.
- **Target Address Label:** Updated the connection field label to cover both Hub and direct-device configurations.

## [0.3.5] - 2026-09-07

### Fixed
- **Reverse-Domain App Collision Protection:** Filtered generic top-level domain prefixes (`com`, `org`, `net`, etc.) and system tags (`desktop`, `client`, `player`, `exe`, `win`, etc.) from fuzzy matching tokens in `match_app_names`. Prevents reverse-domain package IDs (e.g. `com.deezer.deezer-desktop` and `com.riotgames.RiotGames.RiotClient`) from colliding and unintentionally cross-ignoring or wiping each other.
- **Exact Stem Comparison:** Added direct base executable stem matching in `match_app_names` to accurately link executable variants (e.g. `spotify.exe` vs `spotify`) without broad substring collisions.

### Changed
- **Music & Media Friendly Name Scope:** Trimmed `KNOWN_APP_NAMES` and package heuristics to strictly focus on music and media playback applications. Non-media background applications (browsers, game clients, chat apps) format cleanly via their executable name without generic aliases.
- **Reverse-Domain Name Formatting:** Added reverse-domain stripping to `get_friendly_app_name` so package IDs like `com.deezer.deezer-desktop` automatically resolve to clean display names (`Deezer`) without requiring manual renaming.

---

## [0.3.4] - 2026-09-04

### Added
- **Permanent Program Removal & Ignore List:** Clicking `✕` on any detected media app permanently removes it from detected programs and adds it to `ignored_apps`. Ignored apps will never be auto-detected or registered during background polling scans.
- **Hidden / Ignored Programs Management:** Added an expandable "Hidden (N)" tray in the dashboard with `+ Restore` buttons to un-ignore applications. Typing an app into `+ Add` also automatically restores it.
- **Dormant Session Filtering:** Background session scans now ignore dormant/idle background processes (e.g., VoIP clients, games, launchers) and only register sessions with active playing or paused media.
- **High-Contrast Dark Theme:** Upgraded the UI palette with deep charcoal backgrounds (`#0c0d12` / `#151821`), crisp white text (`#ffffff`), emerald green for Allow/Syncing (`#22c55e`), coral red for Block/Errors (`#ef4444`), and amber for Paused.
- **Dedicated Dashboard Template:** Extracted webview HTML/CSS/JS template from `ui_webview.py` into standalone `dashboard.html`.
- **Exact Working Dependency Lock:** Added `requirements-lock.txt` for reproducible packaging.

### Changed
- **Default Window Height:** Increased window height from 720px to 820px to comfortably display all controls and settings without vertical scrollbars.

### Fixed
- **Config Path Resolution:** Ensured `get_config_path()` resolves properly when `Config()` is instantiated with default arguments.

---

## [0.3.3] - 2026-08-30

### Added
- **Periodic Heartbeat Keep-Alives:** Added a 30-second background keep-alive loop during active playback in Hub mode to continuously refresh the Hub's watchdog timer.
- **Graceful Windows OS Shutdown / Logoff Hook:** Registered a Win32 console control handler (`SetConsoleCtrlHandler`) via `ctypes` to catch `CTRL_SHUTDOWN_EVENT`, `CTRL_LOGOFF_EVENT`, and `CTRL_CLOSE_EVENT`, immediately dispatching a clean stop signal (`DELETE /image`) before the OS terminates the process.
- **Synchronous Exit Stopping:** Added `send_stopped_sync()` and updated tray exit/atexit cleanup to guarantee the display is cleared instantly when closing the companion app or shutting down Windows.

---

## [0.3.2] - 2026-08-29

### Fixed
- **Filter List Auto-Save Race Condition:** Fixed dashboard startup race condition where early `setMode()` execution triggered auto-save before filter lists were hydrated from disk, preventing `blacklist` / `whitelist` from being cleared on launch.
- **Form Save & Filter Rule Isolation:** Decoupled preference saves (Hub address, autostart, clear delay) from filter rules so general setting updates never tamper with or overwrite program blocklists.
- **Session Event Listener Deduplication:** Replaced app name deduplication with session instance ID (`id(session)`) in `MediaListener`, ensuring event listeners are attached cleanly when video players or browsers destroy and recreate WinRT sessions across episodes or tracks.
- **Known Application Names:** Added friendly name definitions for `Plex`, `MPV`, and `Fladder`.

---

## [0.3.1] - 2026-08-29

### Fixed
- **Multi-Tier Media Session Prioritization:** Fixed session resolution bug where blocked sessions (e.g. Plezy) could remain displayed when an allowed player (e.g. Spotify) was active or paused. Implemented numerical scoring to prioritize allowed active music over background video or closed sessions.
- **Asynchronous Artwork Arrival Handling:** Fixed race condition where Spotify's delayed album art update (buffered 100ms after track text) was skipped due to duplicate state key deduplication.
- **Paused Track Metadata & Art:** Extracted full track title, artist, album, and artwork for paused sessions so the dashboard and tray accurately display paused songs rather than falling back to empty idle.
- **WinRT COM Disconnection Auto-Recovery:** Added automatic recovery from COM/RPC disconnections (`RPC_E_DISCONNECTED` / `0x80010108`) after Windows sleep, hibernate, or lock.
- **Zombie / Closed Session Filtering:** Explicitly filtered out `STATUS_CLOSED` sessions to prevent dead browser tabs from interfering with active media sessions.
- **UWP & App Identifier Normalization:** Enhanced token-based matching in `is_app_allowed` to handle UWP package family names (e.g. `SpotifyAB.SpotifyMusic_...`), clean base stems, and standard `.exe` players without false positive token collisions.
- **Artwork Stream Isolation:** Prevented thumbnail leakage across different tracks or players.
- **Async Concurrency Lock:** Serialized media evaluations using an `asyncio.Lock()` to prevent out-of-order execution during rapid track skipping.
- **Friendly App Name in UI:** Displays clean app names (`Spotify`, `Plezy`, `Apple Music`) instead of raw file paths or package IDs in the web dashboard.

---

## [0.3.0] - 2026-08-29

### Added
- **Streamlined Program Filtering (Allow & Block):** Introduced customizable program filtering with three operation modes:
  - `Off (Allow All)`: All detected media players sync without restriction.
  - `Block Mode`: Disables synchronization for blocked programs (e.g. `chrome.exe`, `msedge.exe`, Discord, games) while allowing all other media players.
  - `Allow Mode`: Strict mode. Only permits explicitly approved media players (e.g. `Spotify.exe`, `Apple Music`).
- **Dynamic Program Discovery:** Automatically detects active media players on Windows in real-time and registers them in the dashboard with clean human-readable names and timestamps.
- **Dedicated Allow / Block Toggles:** 1-click `[ Allow ]` and `[ Block ]` pills per program with immediate status reflection.
- **Smart Session Fallback:** When Windows' currently focused session is blocked by a filter rule, Tuneshine automatically inspects background media sessions to keep music syncing uninterrupted.
- **Real-Time Hero Card Status:** Displays `BLOCKED` (red) status and app details whenever active playback is filtered out.
- **Automated Installer Rebuild:** Installer automatically detects modified Python source code and recompiles `dist\TuneshineWindows.exe` prior to installation.

---

## [0.2.0] - 2026-08-29

### Added
- **Start in System Tray:** Companion now starts quietly in the system tray by default without popping up the dashboard window.
- **"Start Minimized to Tray" Setting:** Added preferences toggle switch to easily configure whether the dashboard opens on launch.
- **Command Line Flags:** Added `--show` / `--dashboard` (force visible) and `--tray` / `--minimized` / `--hidden` (force hidden) launch options.
- **Config Location Indicator:** Added active configuration file indicator in the dashboard footer with one-click opening of the config folder in Windows File Explorer.

### Fixed
- **Default Service Name:** Set default service name to `Spotify` across hub and standalone payloads.
- **Settings Persistence to File:** Guaranteed immediate `config.json` file saving across all inputs (text inputs auto-save on change/blur/Enter; toggles auto-save on switch).
- **Configuration Property Setters:** Added complete setters with type casting and auto-save for `clear_delay`, `service_name`, `start_in_tray`, and `autostart`.
- **Portable & Local Config Support:** Added resolution of local `config.json` in working/application directory before falling back to `%APPDATA%\tuneshine-windows\config.json`.
- **Windows Autostart Registry for Frozen Executables:** Fixed startup registry entry command to properly point to compiled `TuneshineWindows.exe` without appending `main.py`.

---

## [0.1.0] - 2026-08-28

### Added
- **Native Windows SMTC Integration:** Hooks directly into Windows 10/11 WinRT `GlobalSystemMediaTransportControlsSessionManager` to capture real-time playback metadata and high-res cover art.
- **Universal Player Support:** Out-of-the-box support for Spotify, Apple Music, Tidal, YouTube (Chrome/Firefox/Edge), Foobar2000, VLC, and local media.
- **Dual Operation Modes:**
  - `Tuneshine Hub (Offload)`: Forwards raw artwork and metadata to a `tuneshine-hub` Docker instance.
  - `Direct to Device (Standalone)`: Encodes 64×64 lossless WebP locally via Pillow and sends directly to physical Tuneshine hardware.
- **System Tray Interface:**
  - Minimalist dynamic thin-border square tray icon reflecting playback state (Emerald Green = Playing, Amber = Paused, Silver = Idle).
  - Target host & operation mode configuration popup.
  - Sync pause/resume toggle.
  - Auto-launch on Windows Startup toggle.
- **Artwork Hash Deduplication:** Computes SHA256 checksums of artwork & metadata to eliminate redundant network transmissions.
- **1-Click Packaging & Installer:** Bundled standalone executable (`TuneshineWindows.exe`) with `Install.bat` and `Uninstall.bat`.
