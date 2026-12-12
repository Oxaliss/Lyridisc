<p align="center">
  <img src="assets/logo.png" width="160" alt="Lyridisc Logo" />
</p>

<h1 align="center">Lyridisc 🎵</h1>

<p align="center">
  A lightweight, transparent, click-through <strong>Windows 10/11 Desktop Music Visualizer</strong> built for <strong>Spotify</strong> — featuring a spinning vinyl disc with curved groove typography, real 64-bar logarithmic FFT spectrum, adaptive album-color glow, dual bass shockwaves, floating ember sparks, and 4-way kinetic synced lyrics.
</p>

## ✨ Features
- **True Click-Through Desktop Layer:** Runs frameless with no taskbar/Alt+Tab clutter and 100% mouse click-through (`WS_EX_TRANSPARENT`), sitting cleanly over your Windows wallpaper on Windows 10 and Windows 11 (including 24H2+).
- **Real 64-Bar Logarithmic FFT Equalizer (0% Discord Bleed):** Analyzes real `35 Hz – 14 kHz` WASAPI loopback frequencies gated strictly by `Spotify.exe`'s own Windows audio session (`pycaw`), with automatic headphone/speaker hot-swap recovery.
- **Spinning Vinyl Groove Typography & Smooth Track Transitions:** Curves `ARTIST - TITLE` directly along the spinning black vinyl grooves in adaptive album colors, smartly trims padded SMTC covers without cutting clean 1:1 album art, and animates track changes smoothly.
- **Dual Bass Shockwaves & Floating Sparks:** Emits primary + echo shockwave rings and glowing ember particles on heavy `25–115 Hz` sub-bass drops.
- **4-Way Kinetic Synced Lyrics:** Fetches timestamped lyrics via `LRCLIB` with automatic `NetEase` / `Musixmatch` (`syncedlyrics`) fallback (supporting multi-timestamp & Enhanced LRC cleanup), flowing punchy phrases in from alternating directions.
- **Near-0% Idle CPU/GPU:** Automatically sleeps Canvas rendering and throttles polling whenever playback is paused or the widget is hidden.
- **System Tray Controls:**
  - Show / Hide widget
  - **Size:** `Small` / `Normal` / `Large`
  - **Swap Layout:** `Lyrics ↔ Vinyl`
  - **Switch Monitor:** Automatically appears on multi-monitor setups
  - **Quit**
- **Hardened Localhost Server:** Explicit route allowlist, `Host` & Fetch Metadata validation against DNS rebinding/cross-site probes, CSP headers, and per-process cryptographic token protection against browser CSRF.

## 📋 Requirements
- **OS:** Windows 10 or Windows 11 (with **Microsoft Edge WebView2 Runtime**, pre-installed on modern Windows 10/11)
- **Python:** 3.10+ (tested on Python 3.12)
- **Spotify Desktop** app for Windows

## 🚀 Quick Start

```powershell
git clone https://github.com/Oxaliss/Lyridisc.git
cd Lyridisc
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe desktop_widget.py
```

Or simply double-click `LYRIDISC.cmd` — on first run it checks for Python (offering one-click install via `winget` if missing), sets up `.venv`, installs dependencies, and creates a Desktop shortcut with the Lyridisc icon automatically. See `OKU_BENI.txt` for a plain-text Turkish guide.

## 🛠️ Tech Stack
- **Backend:** Python 3.12, `pycaw`, `comtypes`, `pyaudiowpatch`, `numpy`, `Pillow`, `winrt`, `syncedlyrics`
- **Frontend / Window:** HTML5 Canvas, SVG `<textPath>`, CSS Keyframes, `pywebview`, `pystray`, `pywin32`

## 📄 License
MIT License — see [LICENSE](LICENSE).
