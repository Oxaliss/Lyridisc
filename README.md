<p align="center">
  <img src="assets/logo.png" width="144" alt="Lyridisc Logo" />
</p>

<h1 align="center">Lyridisc</h1>

<p align="center">
  <strong>Transparent, click-through Windows 10/11 desktop audio visualizer &amp; synced lyrics overlay for Spotify.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/License-MIT-22c55e?style=flat-square" alt="MIT License" />
</p>

---

Lyridisc renders a hardware-accelerated vinyl disc, real-time 64-bar logarithmic FFT spectrum, and kinetic synced lyrics directly onto the Windows desktop wallpaper layer (`WorkerW`). It operates locally via Windows Media (`SMTC`) and `WASAPI` loopback — requiring **no Spotify API keys, OAuth login, or background account access**.

## Key Features

- **Click-Through Desktop Integration:** Attaches directly to the Windows `WorkerW` wallpaper layer (Windows 10, Windows 11 23H2, and 24H2+) with `WS_EX_TRANSPARENT` and `WS_EX_TOOLWINDOW` flags — zero taskbar or Alt+Tab clutter and unobstructed desktop icon interaction.
- **Session-Isolated 64-Bar Logarithmic FFT Spectrum:** Captures `35 Hz – 14 kHz` system audio over `WASAPI` loopback with `NumPy` AGC normalization, strictly gated by `Spotify.exe`'s per-process Windows audio meter (`pycaw`) to prevent crosstalk from other applications. Automatically recovers on output device hot-swaps (e.g., speakers to headphones).
- **Vinyl Disc & Adaptive Color Engine:** Renders `ARTIST - TITLE` along curved SVG grooves (`<textPath>`), extracts dominant accent colors from album artwork, trims padded SMTC thumbnails while preserving native 1:1 covers, and reacts to `25–115 Hz` sub-bass transients.
- **Multi-Provider Synced Lyrics:** Retrieves timestamped lyrics from `LRCLIB` with automatic `NetEase` / `Musixmatch` (`syncedlyrics`) fallback, version-variant filtering (Studio vs. Acoustic/Remix/Live), and Enhanced LRC tag sanitization.
- **Near-Zero Idle Overhead:** Suspends `requestAnimationFrame` canvas rendering and throttles polling automatically when playback is paused or the overlay is hidden.
- **Multi-Monitor & System Tray Support:** Toggle visibility, switch UI scale (`Small` / `Normal` / `Large`), swap `Lyrics ↔ Vinyl` layout, and move across displays from the system tray.

## Architecture

```mermaid
flowchart LR
    SP["Spotify Desktop"] --> SMTC["WinRT SMTC<br/>(Metadata, Timeline, Artwork)"]
    SP --> PYCAW["pycaw Audio Session<br/>(Process-Level Gate)"]
    SYS["WASAPI Loopback"] --> FFT["NumPy 64-Bar Log-FFT<br/>+ Sub-Bass Detector"]
    PYCAW --> FFT
    SMTC --> SRV["Hardened Localhost Server<br/>(127.0.0.1 ThreadingHTTPServer)"]
    FFT --> SRV
    LRC["LRCLIB / syncedlyrics"] --> SRV
    SRV --> WV["Edge WebView2<br/>(HTML5 Canvas + SVG)"]
    WV --> WIN["Win32 WorkerW Layer<br/>(Frameless, Click-Through)"]
```

## Security Design

Although Lyridisc runs an internal localhost HTTP server (`127.0.0.1`) for IPC between Python and WebView2, it applies defense-in-depth controls:

- **Loopback-Only Binding & Dynamic Port Fallback:** Never binds to `0.0.0.0` or external interfaces.
- **DNS Rebinding & Cross-Site Protection:** Strict `Host` allowlist (`127.0.0.1` / `localhost`) and `Sec-Fetch-Site` Fetch Metadata validation on every request.
- **CSRF Protection:** State-changing requests (`POST /api/ui`) require a per-process cryptographic token (`secrets.token_urlsafe(32)`) verified via `secrets.compare_digest`, with payload size (`4 KB`) and numeric bounds checks.
- **XSS Mitigation:** External metadata and lyrics are rendered exclusively via `textContent` under a strict `Content-Security-Policy` (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`).

## Requirements

- **OS:** Windows 10 or Windows 11 (with **Microsoft Edge WebView2 Runtime**, pre-installed on modern Windows builds)
- **Python:** 3.10+ (tested on Python 3.12)
- **Media Player:** Spotify Desktop for Windows

## Quick Start

### Option 1 — One-Click Launcher (Recommended)
1. Download or clone this repository into a permanent folder.
2. Double-click **`LYRIDISC.cmd`**.
   - Checks for Python 3.10+ (offers automated installation via `winget` if missing), creates an isolated `.venv`, installs dependencies, and creates a Desktop shortcut automatically.
   - A Turkish setup guide is available in [OKU_BENI.txt](OKU_BENI.txt).

### Option 2 — Manual CLI Setup

```powershell
git clone https://github.com/Oxaliss/Lyridisc.git
cd Lyridisc
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe desktop_widget.py
```

## System Tray Controls

Right-click the **Lyridisc** icon in the Windows system tray:

| Control | Description |
| --- | --- |
| **Show / Hide** | Toggles the desktop overlay on or off |
| **Size** | Switches scale between `Small`, `Normal`, and `Large` |
| **Swap Layout** | Flips `Lyrics ↔ Vinyl` column order |
| **Switch Monitor** | Cycles the overlay across connected displays (shown on multi-monitor setups) |
| **Quit** | Cleanly terminates background threads and exits |

## Tech Stack

- **Backend & Audio DSP:** Python 3.12, `pyaudiowpatch`, `numpy`, `pycaw`, `comtypes`, `winrt`, `Pillow`, `requests`, `syncedlyrics`
- **Desktop Window & UI:** `pywebview` (Edge WebView2), `pywin32`, `pystray`, HTML5 Canvas, SVG `<textPath>`, CSS Animations

## License

Released under the [MIT License](LICENSE).
