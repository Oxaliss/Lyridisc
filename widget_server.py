"""Low-CPU local server for Lyridisc: Pure Spotify-only audio meter + Windows Media + LRCLIB."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
import pyaudiowpatch as pyaudio
from PIL import Image
import requests

BASE_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = BASE_DIR / "index.html"
PORT = 8770
NUM_BARS = 64
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
INTERNAL_TOKEN = secrets.token_urlsafe(32)
MAX_POST_BYTES = 4096

LRC_TIME_RE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
ENHANCED_LRC_TAG_RE = re.compile(r"<\d+:\d+(?:\.\d+)?>")
CREDIT_RE = re.compile(r"^(作曲|作词|制作人|编曲|混音|人声|母带|录音|吉他|贝斯|鼓|和声)\s*[:：]")

STATE_LOCK = threading.Lock()
SPECTRUM: list[float] = [0.0] * NUM_BARS
BASS_LEVEL: float = 0.0
SPOTIFY_ACTIVE: bool = False
SPOTIFY_PEAK: float = 0.0
LOOPBACK_ACTIVE: bool = False
MEDIA_STATE: dict[str, Any] = {
    "title": "Spotify Bekleniyor",
    "artist": "Spotify'dan bir şarkı başlat",
    "album": "",
    "status": "PAUSED",
    "position": 0.0,
    "duration": 0.0,
    "ui_scale": 1.0,
    "layout_swapped": False,
    "thumbnail": "",
    "accent_color": [251, 191, 36],
    "lyrics": [],
    "plain_lyrics": "",
}
LYRICS_CACHE: dict[str, tuple[list[dict[str, Any]], str]] = {}
STOP_EVENT = threading.Event()


def parse_lrc(lrc_text: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for raw in lrc_text.splitlines():
        stripped = raw.strip()
        timestamps = LRC_TIME_RE.findall(stripped)
        if not timestamps:
            continue
        text = LRC_TIME_RE.sub("", stripped)
        text = ENHANCED_LRC_TAG_RE.sub("", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text or CREDIT_RE.match(text):
            continue
        for mins_str, secs_str in timestamps:
            t = round(int(mins_str) * 60 + float(secs_str), 2)
            lines.append({"time": t, "text": text})
    lines.sort(key=lambda x: x["time"])
    return lines


def _cache_lyrics(key: str, value: tuple[list[dict[str, Any]], str]) -> None:
    if len(LYRICS_CACHE) >= 128 and key not in LYRICS_CACHE:
        LYRICS_CACHE.pop(next(iter(LYRICS_CACHE)), None)
    LYRICS_CACHE[key] = value


def fetch_lyrics(artist: str, title: str, album: str = "", duration: float = 0.0) -> tuple[list[dict[str, Any]], str]:
    dur_bucket = int(round(duration)) if duration > 10 else 0
    key = f"{artist.lower()}::{title.lower()}::{dur_bucket}"
    if key in LYRICS_CACHE:
        return LYRICS_CACHE[key]
    if not title or title == "Spotify Bekleniyor":
        return [], ""

    candidates: list[tuple[float, list[dict[str, Any]], str]] = []

    variant_words = (
        "akustik", "acoustic", "remix", "live", "canlı",
        "slowed", "sped up", "karaoke", "instrumental", "unplugged", "demo",
    )
    title_lower = title.strip().lower()
    title_variants = {v for v in variant_words if v in title_lower}

    def add_candidate(item: dict[str, Any]) -> None:
        synced = item.get("syncedLyrics") or ""
        if not synced:
            return
        item_title = (item.get("trackName") or "").strip().lower()
        item_variants = {v for v in variant_words if v in item_title}
        # Never match a different recording variant (e.g. Studio track vs Acoustic/Remix/Live)
        if item_variants != title_variants:
            return
        parsed = parse_lrc(synced)
        if not parsed:
            return
        item_dur = float(item.get("duration") or 0.0)
        last_t = parsed[-1]["time"]
        # Penalize corrupted LRCs whose timestamps go past the actual song duration
        overrun_penalty = 500.0 if (duration > 10 and last_t > duration + 5.0) else 0.0
        title_penalty = 0.0 if item_title == title_lower else 15.0
        dur_diff = abs(item_dur - duration) if (duration > 10 and item_dur > 0) else 0.0
        score = dur_diff + title_penalty + overrun_penalty
        candidates.append((score, parsed, item.get("plainLyrics") or ""))

    try:
        if duration > 10:
            r_get = requests.get(
                "https://lrclib.net/api/get",
                params={
                    "track_name": title,
                    "artist_name": artist,
                    "album_name": album,
                    "duration": int(round(duration)),
                },
                timeout=6,
            )
            if r_get.status_code == 200:
                add_candidate(r_get.json())

        resp = requests.get(
            "https://lrclib.net/api/search",
            params={"track_name": title, "artist_name": artist},
            timeout=6,
        )
        items: list[dict[str, Any]] = []
        if resp.status_code == 200:
            items = resp.json()
            for item in items:
                add_candidate(item)

        # Smart fallback: search by track title only, requiring matching artist token, close duration, and same version type
        if not candidates and duration > 10:
            r_title = requests.get("https://lrclib.net/api/search", params={"q": title}, timeout=6)
            if r_title.status_code == 200:
                variant_words = (
                    "akustik", "acoustic", "remix", "live", "canlı",
                    "slowed", "sped up", "karaoke", "instrumental", "unplugged", "demo",
                )
                title_lower = title.lower()
                title_variants = {v for v in variant_words if v in title_lower}
                artist_tokens = [
                    tok for tok in re.split(r"[\s,&/+\-()]+", artist.lower()) if len(tok) >= 4
                ]
                for item in r_title.json():
                    item_artist = (item.get("artistName") or "").lower()
                    item_title = (item.get("trackName") or "").lower()
                    item_dur = float(item.get("duration") or 0.0)
                    item_variants = {v for v in variant_words if v in item_title}
                    # Reject mismatched recordings (e.g. studio track vs Acoustic/Remix/Live)
                    if item_variants != title_variants:
                        continue
                    if artist_tokens and any(tok in item_artist for tok in artist_tokens):
                        if item_dur > 0 and abs(item_dur - duration) <= 6.0:
                            add_candidate(item)

        if candidates:
            candidates.sort(key=lambda x: x[0])
            best_score, best_parsed, best_plain = candidates[0]
            if best_score < 100.0:
                if dur_bucket > 0:
                    _cache_lyrics(key, (best_parsed, best_plain))
                return best_parsed, best_plain

        # Fallback to NetEase / Musixmatch via syncedlyrics when LRCLIB is missing or corrupted
        try:
            import syncedlyrics

            sl_raw = syncedlyrics.search(f"{title} {artist}", providers=["NetEase", "Musixmatch"])
            if sl_raw:
                sl_parsed = parse_lrc(sl_raw)
                if sl_parsed:
                    plain_out = best_plain if candidates else ""
                    if dur_bucket > 0:
                        _cache_lyrics(key, (sl_parsed, plain_out))
                    return sl_parsed, plain_out
        except Exception:
            pass

        if candidates:
            _, best_parsed, best_plain = candidates[0]
            if duration > 10 and best_parsed[-1]["time"] > duration + 5.0:
                scale = max(0.5, (duration - 4.0) / best_parsed[-1]["time"])
                best_parsed = [
                    {"time": round(line["time"] * scale, 2), "text": line["text"]}
                    for line in best_parsed
                ]
            if dur_bucket > 0:
                _cache_lyrics(key, (best_parsed, best_plain))
            return best_parsed, best_plain
        if items:
            plain = items[0].get("plainLyrics") or ""
            if dur_bucket > 0:
                _cache_lyrics(key, ([], plain))
            return [], plain
    except Exception:
        pass

    if dur_bucket > 0:
        _cache_lyrics(key, ([], ""))
    return [], ""


def _resolve_default_loopback(p: pyaudio.PyAudio) -> tuple[int, dict[str, Any]]:
    """Return (default_output_index, loopback_device_info) for current WASAPI default speakers/headphones."""
    wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    out_idx = int(wasapi_info["defaultOutputDevice"])
    default_speakers = p.get_device_info_by_index(out_idx)
    if not default_speakers.get("isLoopbackDevice"):
        for loopback in p.get_loopback_device_info_generator():
            if default_speakers["name"] in loopback["name"]:
                default_speakers = loopback
                break
    return out_idx, default_speakers


def subbass_loop() -> None:
    """Measure real 32-band mirrored (64-bar) logarithmic FFT spectrum + 25-115 Hz sub-bass from WASAPI loopback."""
    global BASS_LEVEL, SPECTRUM, LOOPBACK_ACTIVE

    half_bars = NUM_BARS // 2

    while not STOP_EVENT.is_set():
        p = None
        stream = None
        try:
            p = pyaudio.PyAudio()
            _, loopback_dev = _resolve_default_loopback(p)
            rate = int(loopback_dev["defaultSampleRate"])
            channels = int(loopback_dev["maxInputChannels"])
            chunk = 1024
            stream = p.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=loopback_dev["index"],
                frames_per_buffer=chunk,
            )
            freqs = np.fft.rfftfreq(chunk, 1.0 / rate)
            bass_mask = (freqs >= 25) & (freqs <= 115)
            window = np.hanning(chunk)

            # Precompute 32 logarithmic frequency bands (35 Hz -> 14 kHz)
            max_freq = min(14000.0, rate * 0.45)
            edges = np.geomspace(35.0, max_freq, half_bars + 1)
            band_indices: list[np.ndarray] = []
            for b in range(half_bars):
                idx = np.where((freqs >= edges[b]) & (freqs < edges[b + 1]))[0]
                if len(idx) == 0:
                    nearest = int(np.argmin(np.abs(freqs - 0.5 * (edges[b] + edges[b + 1]))))
                    idx = np.array([nearest], dtype=np.int64)
                band_indices.append(idx)

            # Gentle perceptual tilt (music naturally has less energy at high frequencies)
            band_tilt = np.linspace(0.80, 1.85, half_bars, dtype=np.float32)
            band_avg = np.full(half_bars, 0.25, dtype=np.float32)
            prev_half = np.zeros(half_bars, dtype=np.float32)

            rms_env = 0.02
            avg_bass = 0.25
            kick_env = 0.0
            silent_while_spotify_frames = 0

            with STATE_LOCK:
                LOOPBACK_ACTIVE = True

            while not STOP_EVENT.is_set():
                raw = stream.read(chunk, exception_on_overflow=False)
                with STATE_LOCK:
                    sp_peak = SPOTIFY_PEAK
                    sp_found = SPOTIFY_ACTIVE
                    is_playing = MEDIA_STATE["status"] == "PLAYING"

                if not is_playing or (sp_found and sp_peak < 0.004):
                    silent_while_spotify_frames = 0
                    kick_env = kick_env * 0.70 if kick_env > 0.002 else 0.0
                    prev_half = np.where(prev_half > 0.002, prev_half * 0.76, 0.0)
                    mirrored = np.concatenate([prev_half, prev_half[::-1]])
                    with STATE_LOCK:
                        BASS_LEVEL = round(float(kick_env), 3)
                        SPECTRUM = [round(float(v), 3) for v in mirrored]
                    continue

                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                if channels > 1:
                    samples = samples.reshape(-1, channels).mean(axis=1)
                if len(samples) != chunk:
                    continue

                # Detect dead/switched audio device (e.g., wireless headset sleep or output change)
                max_int16 = float(np.max(np.abs(samples)))
                if max_int16 < 2.0 and sp_found and sp_peak > 0.03:
                    silent_while_spotify_frames += 1
                    if silent_while_spotify_frames > 45:
                        with STATE_LOCK:
                            LOOPBACK_ACTIVE = False
                        break
                    continue
                silent_while_spotify_frames = 0

                with STATE_LOCK:
                    LOOPBACK_ACTIVE = True

                # Adaptive volume normalization (AGC) so low Windows master volume still drives full vibrant bars & bass
                samples = samples / 32768.0
                frame_rms = float(np.sqrt(np.mean(samples * samples)))
                rms_env = max(frame_rms, rms_env * 0.96 + frame_rms * 0.04)
                gain = 0.18 / max(rms_env, 0.0015)
                gain = min(gain, 90.0)
                norm_samples = np.clip(samples * gain, -1.5, 1.5)

                mag = np.abs(np.fft.rfft(norm_samples * window))

                # 1. Sub-bass kick detector (25-115 Hz) on AGC-normalized signal
                raw_bass = float(np.mean(mag[bass_mask])) if np.any(bass_mask) else 0.0
                avg_bass = avg_bass * 0.92 + raw_bass * 0.08
                ratio = raw_bass / max(0.05, avg_bass)
                hit = min(1.0, max(0.0, (raw_bass * 0.085) ** 1.15 * (0.65 + 0.70 * max(0.0, ratio - 0.85))))
                if sp_found:
                    hit *= min(1.0, (sp_peak ** 0.45) * 1.2)
                kick_env = hit if hit > kick_env else kick_env * 0.84 + hit * 0.16

                # 2. Real 32-band logarithmic FFT spectrum (volume-independent shape, Spotify-gated energy)
                raw_bands = np.array([float(np.mean(mag[idx])) for idx in band_indices], dtype=np.float32)
                band_avg = band_avg * 0.96 + np.maximum(raw_bands, 0.05) * 0.04
                norm = np.log1p(raw_bands * band_tilt * 0.45) / np.log1p(band_avg * 1.45 + 1.2)
                target = np.clip(norm ** 1.05, 0.0, 1.0)

                if sp_found:
                    sp_gate = min(1.0, (sp_peak ** 0.50) * 1.25)
                    target *= sp_gate

                # Smooth temporal attack/release + gentle 3-tap spatial smoothing
                prev_half = np.where(
                    target > prev_half,
                    prev_half * 0.35 + target * 0.65,
                    prev_half * 0.78 + target * 0.22,
                )
                padded = np.pad(prev_half, (1, 1), mode="edge")
                smoothed = 0.20 * padded[:-2] + 0.60 * padded[1:-1] + 0.20 * padded[2:]
                mirrored = np.concatenate([smoothed, smoothed[::-1]])

                with STATE_LOCK:
                    BASS_LEVEL = round(float(kick_env), 3)
                    SPECTRUM = [round(float(v), 3) for v in mirrored]
        except Exception:
            with STATE_LOCK:
                LOOPBACK_ACTIVE = False
                BASS_LEVEL = 0.0
            STOP_EVENT.wait(1.0)
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if p is not None:
                try:
                    p.terminate()
                except Exception:
                    pass


def spotify_visualizer_loop() -> None:
    """Drive 64-bar radial spectrum strictly from Spotify.exe's own Windows audio meter (isolated from other system audio)."""
    global SPECTRUM, SPOTIFY_PEAK, SPOTIFY_ACTIVE
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

    comtypes.CoInitialize()
    prev = [0.0] * NUM_BARS
    phase = 0.0
    last_refresh = 0.0
    meters: list[Any] = []

    try:
        while not STOP_EVENT.is_set():
            now = time.monotonic()
            if now - last_refresh > 2.0 or not meters:
                meters = []
                try:
                    for session in AudioUtilities.GetAllSessions():
                        if session.Process and "spotify" in session.Process.name().lower():
                            meters.append(session._ctl.QueryInterface(IAudioMeterInformation))
                except Exception:
                    pass
                last_refresh = now

            peak = 0.0
            for m in meters:
                try:
                    val = float(m.GetPeakValue())
                    if val > peak:
                        peak = val
                except Exception:
                    meters = []
                    break

            with STATE_LOCK:
                SPOTIFY_PEAK = peak
                SPOTIFY_ACTIVE = bool(meters)
                is_playing = MEDIA_STATE["status"] == "PLAYING"
                loopback_ok = LOOPBACK_ACTIVE

            # When WASAPI FFT loopback is active, it drives the real 64-bar spectrum; keep synthetic wave as fallback only
            if loopback_ok:
                time.sleep(0.03 if is_playing else 0.12)
                continue

            if not is_playing or peak < 0.002:
                if any(v > 0.001 for v in prev):
                    prev = [round(v * 0.72, 3) if v > 0.001 else 0.0 for v in prev]
                    with STATE_LOCK:
                        SPECTRUM = list(prev)
                    time.sleep(0.03)
                else:
                    time.sleep(0.12)
                continue

            phase += 0.16 + peak * 0.25
            energy = min(1.0, (peak ** 0.65) * 1.25)
            new_bars: list[float] = []

            for i in range(NUM_BARS):
                wave = (
                    0.52
                    + 0.28 * math.sin(i * 0.42 + phase)
                    + 0.20 * math.cos(i * 0.85 - phase * 1.35)
                )
                target = min(1.0, max(0.0, energy * wave))
                smoothed = prev[i] * 0.40 + target * 0.60 if target > prev[i] else prev[i] * 0.75 + target * 0.25
                new_bars.append(round(smoothed, 3))

            prev = new_bars
            with STATE_LOCK:
                SPECTRUM = new_bars
            time.sleep(0.03)
    finally:
        comtypes.CoUninitialize()


def extract_accent_color(img: Image.Image) -> list[int]:
    """Pick a vibrant dominant color from the album cover (avoiding dark/gray tones)."""
    try:
        small = img.resize((24, 24)).convert("RGB")
        best_score = -1.0
        best_rgb = [251, 191, 36]
        for r, g, b in small.getdata():
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / 255.0
            lum = mx / 255.0
            if lum < 0.25 or sat < 0.2:
                continue
            score = sat * 1.6 + lum * 0.8
            if score > best_score:
                best_score = score
                best_rgb = [int(r), int(g), int(b)]
        return best_rgb
    except Exception:
        return [251, 191, 36]


def clean_spotify_thumbnail(raw_bytes: bytes) -> tuple[str, list[int]]:
    """Smartly trim Spotify SMTC black padding/watermark only when detected; preserve clean square covers."""
    try:
        img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        w, h = img.size
        arr = np.asarray(img, dtype=np.uint8)
        bright = arr.max(axis=2) > 18

        # Check whether the outer frame is actually dark padding (not a full-bleed cover)
        edge_left = float(bright[:, : max(1, int(w * 0.06))].mean())
        edge_right = float(bright[:, min(w - 1, int(w * 0.94)) :].mean())
        edge_top = float(bright[: max(1, int(h * 0.05)), :].mean())
        has_side_padding = edge_left < 0.12 and edge_right < 0.12

        cropped = img
        if has_side_padding:
            col_mask = bright.mean(axis=0) > 0.05
            row_mask = bright.mean(axis=1) > 0.05
            cols = np.where(col_mask)[0]
            rows = np.where(row_mask)[0]
            if len(cols) > 0 and len(rows) > 0:
                x0, x1 = int(cols[0]), int(cols[-1]) + 1
                y0, y1 = int(rows[0]), int(rows[-1]) + 1

                # If there's a dark separator band above Spotify's bottom watermark strip, stop above it
                inner_row_density = bright[y0:y1, x0:x1].mean(axis=1)
                search_start = int(len(inner_row_density) * 0.60)
                search_end = int(len(inner_row_density) * 0.92)
                if search_end > search_start:
                    dark_rows = np.where(inner_row_density[search_start:search_end] < 0.05)[0]
                    if len(dark_rows) > 0:
                        y1 = y0 + search_start + int(dark_rows[0])

                cw, ch = x1 - x0, y1 - y0
                if cw >= int(w * 0.35) and ch >= int(h * 0.35):
                    # Center-square the detected artwork region
                    side = min(cw, ch)
                    cx = (x0 + x1) // 2
                    cy = (y0 + y1) // 2
                    sx0 = max(0, cx - side // 2)
                    sy0 = max(0, cy - side // 2)
                    cropped = img.crop((sx0, sy0, sx0 + side, sy0 + side))
        elif w != h:
            # Clean non-square cover without dark borders: center-crop to 1:1 square
            side = min(w, h)
            sx0 = (w - side) // 2
            sy0 = (h - side) // 2
            cropped = img.crop((sx0, sy0, sx0 + side, sy0 + side))
        elif edge_top < 0.08:
            # Rare square image with top/bottom black bars only
            row_mask = bright.mean(axis=1) > 0.05
            rows = np.where(row_mask)[0]
            if len(rows) > 0 and (int(rows[-1]) - int(rows[0])) >= int(h * 0.4):
                y0, y1 = int(rows[0]), int(rows[-1]) + 1
                side = min(w, y1 - y0)
                sx0 = (w - side) // 2
                sy0 = y0 + (y1 - y0 - side) // 2
                cropped = img.crop((sx0, sy0, sx0 + side, sy0 + side))

        accent = extract_accent_color(cropped)
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), accent
    except Exception:
        return "data:image/png;base64," + base64.b64encode(raw_bytes).decode("ascii"), [251, 191, 36]


async def _read_smtc_thumbnail(props: Any, wss: Any) -> tuple[str, list[int]] | None:
    if not props.thumbnail:
        return None
    try:
        stream_ref = await props.thumbnail.open_read_async()
        size = int(stream_ref.size)
        if size <= 0:
            return None
        reader = wss.DataReader(stream_ref)
        await reader.load_async(size)
        buf = bytearray(size)
        reader.read_bytes(buf)
        return clean_spotify_thumbnail(bytes(buf))
    except Exception:
        return None


async def poll_windows_media() -> None:
    import winrt.windows.media.control as wmc
    import winrt.windows.storage.streams as wss

    last_track_key = ""
    track_has_thumb = False
    track_thumb_attempts = 0
    track_lyrics_with_dur = False

    while not STOP_EVENT.is_set():
        try:
            mgr = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
            sessions = list(mgr.get_sessions())
            session = next(
                (s for s in sessions if "spotify" in (s.source_app_user_model_id or "").lower()),
                None,
            )
            if session:
                props = await session.try_get_media_properties_async()
                pb = session.get_playback_info()
                tl = session.get_timeline_properties()

                title = (props.title or "").strip()
                artist = (props.artist or "").strip()
                album = (props.album_title or "").strip()
                is_playing = pb.playback_status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING

                pos = tl.position.total_seconds() if tl.position else 0.0
                dur = tl.end_time.total_seconds() if tl.end_time else 0.0
                if is_playing and tl.last_updated_time:
                    elapsed = (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
                    if 0 <= elapsed < 300:
                        pos += elapsed

                track_key = f"{artist}::{title}"
                is_new_track = bool(title) and (track_key != last_track_key)

                if is_new_track:
                    last_track_key = track_key
                    track_has_thumb = False
                    track_thumb_attempts = 0
                    track_lyrics_with_dur = False
                    # Clear old song's lyrics/cover immediately on track change
                    with STATE_LOCK:
                        MEDIA_STATE["thumbnail"] = ""
                        MEDIA_STATE["lyrics"] = []
                        MEDIA_STATE["plain_lyrics"] = ""

                thumb_b64: str | None = None
                accent_rgb: list[int] | None = None
                synced_lyrics: list[dict[str, Any]] | None = None
                plain_lyrics: str | None = None

                # Retry thumbnail fetch if Windows SMTC hadn't populated it on the very first tick
                if title and not track_has_thumb and track_thumb_attempts < 12:
                    track_thumb_attempts += 1
                    thumb_res = await _read_smtc_thumbnail(props, wss)
                    if thumb_res is not None:
                        thumb_b64, accent_rgb = thumb_res
                        track_has_thumb = True

                # Fetch lyrics on track change, and re-fetch once real duration (>10s) arrives from SMTC
                need_lyrics = is_new_track or (bool(title) and not track_lyrics_with_dur and dur > 10.0)
                if need_lyrics:
                    if dur > 10.0:
                        track_lyrics_with_dur = True
                    synced_lyrics, plain_lyrics = await asyncio.to_thread(fetch_lyrics, artist, title, album, dur)

                with STATE_LOCK:
                    MEDIA_STATE["title"] = title or "Spotify Bekleniyor"
                    MEDIA_STATE["artist"] = artist or ""
                    MEDIA_STATE["album"] = album
                    MEDIA_STATE["status"] = "PLAYING" if is_playing else "PAUSED"
                    MEDIA_STATE["position"] = round(max(0.0, pos), 2)
                    MEDIA_STATE["duration"] = round(max(0.0, dur), 2)
                    if thumb_b64 is not None:
                        MEDIA_STATE["thumbnail"] = thumb_b64
                    if accent_rgb is not None:
                        MEDIA_STATE["accent_color"] = accent_rgb
                    if synced_lyrics is not None:
                        MEDIA_STATE["lyrics"] = synced_lyrics
                        MEDIA_STATE["plain_lyrics"] = plain_lyrics or ""
            else:
                with STATE_LOCK:
                    MEDIA_STATE["status"] = "PAUSED"
        except Exception:
            pass
        await asyncio.sleep(0.5)


def media_thread_entry() -> None:
    asyncio.run(poll_windows_media())


class WidgetHandler(BaseHTTPRequestHandler):
    """Hardened localhost-only HTTP handler: explicit route allowlist, Host & CSRF checks, no directory serving."""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in ALLOWED_HOSTS:
            return False
        # Block cross-site browser probes via Fetch Metadata when header is present
        sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site and sec_site not in ("same-origin", "none"):
            return False
        return True

    def _send_bytes(self, code: int, content_type: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'",
            )
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._send_bytes(code, "application/json; charset=utf-8", body)

    def do_GET(self) -> None:
        if not self._valid_host():
            self._send_json(403, {"error": "Forbidden host"})
            return

        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                html_bytes = INDEX_HTML_PATH.read_bytes()
            except OSError:
                self._send_json(404, {"error": "index.html missing"})
                return
            self._send_bytes(200, "text/html; charset=utf-8", html_bytes)
            return

        if path == "/api/spectrum":
            with STATE_LOCK:
                snapshot = {
                    "bars": list(SPECTRUM),
                    "bass": BASS_LEVEL,
                    "status": MEDIA_STATE["status"],
                }
            self._send_json(200, snapshot)
            return

        if path == "/api/now_playing":
            with STATE_LOCK:
                snapshot = dict(MEDIA_STATE)
            self._send_json(200, snapshot)
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._valid_host():
            self._send_json(403, {"error": "Forbidden host"})
            return

        # Require internal per-process token to prevent cross-site browser requests (CSRF)
        token = self.headers.get("X-Lyridisc-Token") or ""
        if not secrets.compare_digest(token, INTERNAL_TOKEN):
            self._send_json(403, {"error": "Unauthorized"})
            return

        path = self.path.split("?", 1)[0]
        if path == "/api/ui":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length"})
                return

            if length < 0 or length > MAX_POST_BYTES:
                self._send_json(413, {"error": "Payload too large"})
                return

            try:
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("JSON object required")
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
                self._send_json(400, {"error": "Invalid JSON payload"})
                return

            with STATE_LOCK:
                if "ui_scale" in data:
                    try:
                        scale = float(data["ui_scale"])
                    except (ValueError, TypeError):
                        self._send_json(400, {"error": "Invalid ui_scale"})
                        return
                    if not math.isfinite(scale):
                        self._send_json(400, {"error": "Non-finite ui_scale"})
                        return
                    MEDIA_STATE["ui_scale"] = round(max(0.65, min(1.4, scale)), 2)
                if "toggle_layout" in data and data["toggle_layout"]:
                    MEDIA_STATE["layout_swapped"] = not bool(MEDIA_STATE.get("layout_swapped", False))
                elif "layout_swapped" in data:
                    MEDIA_STATE["layout_swapped"] = bool(data["layout_swapped"])
                resp = {
                    "ui_scale": MEDIA_STATE["ui_scale"],
                    "layout_swapped": MEDIA_STATE["layout_swapped"],
                }
            self._send_json(200, resp)
            return

        self._send_json(404, {"error": "Not found"})


def start_background_threads() -> ThreadingHTTPServer:
    global PORT
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), WidgetHandler)
    except OSError:
        # Fallback to an OS-assigned free localhost port if 8770 is occupied by another program
        server = ThreadingHTTPServer(("127.0.0.1", 0), WidgetHandler)
        PORT = int(server.server_address[1])
        ALLOWED_HOSTS.update({f"127.0.0.1:{PORT}", f"localhost:{PORT}"})

    threading.Thread(target=spotify_visualizer_loop, daemon=True).start()
    threading.Thread(target=subbass_loop, daemon=True).start()
    threading.Thread(target=media_thread_entry, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    start_background_threads()
    print(f"Lyridisc sunucusu çalışıyor: http://127.0.0.1:{PORT}")
    while not STOP_EVENT.is_set():
        time.sleep(1)
