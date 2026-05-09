#!/usr/bin/env python3
"""Douyin Video Reader - Download, transcribe, and analyze Douyin videos."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import requests

# Cache directory
SKILL_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = SKILL_DIR / "cache"


def resolve_short_url(url: str) -> str:
    """Resolve v.douyin.com short links to full URL."""
    if "v.douyin.com" in url:
        resp = requests.head(url, allow_redirects=True, timeout=15)
        return resp.url
    return url


def extract_video_id(url: str) -> str | None:
    """Extract video ID from various Douyin URL formats."""
    parsed = urlparse(url)

    # Standard: /video/1234567890
    match = re.search(r"/video/(\d+)", parsed.path)
    if match:
        return match.group(1)

    # Modal ID in query params
    qs = parse_qs(parsed.query)
    if "modal_id" in qs:
        return qs["modal_id"][0]

    # Discover path
    match = re.search(r"/discover/(\d+)", parsed.path)
    if match:
        return match.group(1)

    return None


def get_cache_dir(video_id: str) -> Path:
    """Get cache directory for a video."""
    d = CACHE_DIR / video_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_page_with_playwright(url: str, video_id: str) -> dict:
    """Load Douyin page with Playwright and extract metadata + video URL."""
    from playwright.sync_api import sync_playwright

    result = {
        "title": "",
        "author": "",
        "description": "",
        "duration": 0,
        "type": "video",  # or "image"
        "video_url": "",
        "image_urls": [],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
        )
        page = context.new_page()

        # Intercept network requests to capture video URL
        video_urls = []
        def handle_response(response):
            ct = response.headers.get("content-type", "")
            url = response.url
            if "video" in ct or ".mp4" in url or "aweme/v1/play" in url:
                video_urls.append(url)

        page.on("response", handle_response)

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(5000)  # Wait for JS rendering

            # Try to click play button to trigger real video load
            try:
                play_btn = page.query_selector('[data-e2e="video-player"], .xgplayer-start, button[aria-label="play"]')
                if play_btn:
                    play_btn.click()
                    page.wait_for_timeout(3000)
            except Exception:
                pass

            # Extract from page source - look for JSON data in script tags
            metadata = page.evaluate("""() => {
                // Method 1: __NEXT_DATA__
                const nextData = document.getElementById('__NEXT_DATA__');
                if (nextData) {
                    try {
                        const data = JSON.parse(nextData.textContent);
                        const detail = data?.props?.pageProps?.awemeDetail ||
                                       data?.props?.pageProps?.videoData;
                        if (detail) {
                            return {
                                title: detail.desc || detail.title || '',
                                author: detail.author?.nickname || detail.authorInfo?.nickname || '',
                                description: detail.desc || '',
                                duration: detail.video?.duration || detail.duration || 0,
                                type: detail.images ? 'image' : 'video',
                                video_url: detail.video?.play_addr?.url_list?.[0] || '',
                                image_urls: (detail.images || []).map(img =>
                                    img.url_list?.[0] || img.download_url_list?.[0] || ''
                                ).filter(Boolean),
                            };
                        }
                    } catch(e) {}
                }

                // Method 2: Search all script tags for video data
                const scripts = document.querySelectorAll('script');
                for (const script of scripts) {
                    const text = script.textContent || '';
                    if (text.includes('play_addr') || text.includes('video_url')) {
                        try {
                            // Try to find JSON-like data with video info
                            const match = text.match(/\\{[^{}]*play_addr[^{}]*\\}/);
                            if (match) {
                                const parsed = JSON.parse(match[0]);
                                if (parsed.play_addr?.url_list?.[0]) {
                                    return { video_url: parsed.play_addr.url_list[0] };
                                }
                            }
                        } catch(e) {}
                    }
                }

                // Method 3: DOM scraping
                const title = document.querySelector('h1, [data-e2e="video-desc"], .video-info-detail')?.textContent?.trim() || '';
                const author = document.querySelector('[data-e2e="video-author"], .author-name')?.textContent?.trim() || '';
                const videoEl = document.querySelector('video');

                return {
                    title: title,
                    author: author,
                    description: title,
                    duration: videoEl?.duration ? Math.round(videoEl.duration * 1000) : 0,
                    type: 'video',
                    video_url: videoEl?.src || '',
                    image_urls: [],
                };
            }""")

            if metadata:
                result.update(metadata)

            # If no video URL from metadata, try intercepted URLs
            # Filter out placeholder/preview URLs
            if not result["video_url"] and video_urls:
                for vurl in video_urls:
                    if "uuu_265" not in vurl and "placeholder" not in vurl.lower():
                        result["video_url"] = vurl
                        break
                if not result["video_url"] and video_urls:
                    result["video_url"] = video_urls[0]

            # If still no video URL, try extracting from page
            if not result["video_url"]:
                video_url = page.evaluate("""() => {
                    const video = document.querySelector('video');
                    if (video) return video.src || video.currentSrc;
                    const source = document.querySelector('video source');
                    if (source) return source.src;
                    return '';
                }""")
                if video_url and not video_url.startswith("blob:"):
                    result["video_url"] = video_url

        finally:
            browser.close()

    return result


def download_file(url: str, dest: Path, description: str = "file") -> bool:
    """Download a file with progress."""
    try:
        resp = requests.get(url, stream=True, timeout=60, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0",
            "Referer": "https://www.douyin.com/",
        })
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)
        return True
    except Exception as e:
        print(f"[WARN] Failed to download {description}: {e}", file=sys.stderr)
        return False


def find_ffmpeg() -> str:
    """Find ffmpeg executable, check common Windows locations."""
    # Try PATH first
    result = shutil.which("ffmpeg")
    if result:
        return result
    # Common Windows install locations
    import glob
    patterns = [
        r"C:\Users\*\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_*\ffmpeg-*\bin\ffmpeg.exe",
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    ]
    for pattern in patterns:
        matches = glob.glob(pattern, recursive=False)
        if matches:
            return matches[0]
    return "ffmpeg"  # fallback, will fail with clear error

FFMPEG = find_ffmpeg()

def analyze_audio(video_path: Path) -> str:
    """Analyze audio to detect speech/music/silence. Returns 'speech', 'music', or 'silent'."""
    # Step 1: Check if audio stream exists
    try:
        result = subprocess.run(
            [FFMPEG, "-i", str(video_path)],
            capture_output=True, text=True, timeout=30,
        )
        has_audio = any('Stream #' in line and 'Audio:' in line
                        for line in result.stderr.split('\n'))
        if not has_audio:
            return "silent"
    except Exception:
        return "silent"

    # Step 2: Detect silence using ffmpeg silencedetect
    try:
        result = subprocess.run(
            [FFMPEG, "-i", str(video_path), "-af", "silencedetect=n=-50dB:d=2",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=60,
        )
        silence_duration = 0.0
        for line in result.stderr.split('\n'):
            if 'silence_duration:' in line:
                match = re.search(r'silence_duration:\s*([\d.]+)', line)
                if match:
                    silence_duration += float(match.group(1))

        # Get total duration
        duration_match = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.\d+)', result.stderr)
        if duration_match:
            h, m, s = float(duration_match.group(1)), float(duration_match.group(2)), float(duration_match.group(3))
            total_duration = h * 3600 + m * 60 + s
        else:
            total_duration = 60.0

        # If >80% is silence, treat as silent
        if total_duration > 0 and silence_duration / total_duration > 0.8:
            return "silent"
    except Exception:
        pass

    # Step 3: Check volume levels
    try:
        result = subprocess.run(
            [FFMPEG, "-i", str(video_path), "-af", "volumedetect",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=60,
        )
        max_volume = -100.0
        mean_volume = -100.0
        for line in result.stderr.split('\n'):
            if 'max_volume:' in line:
                match = re.search(r'max_volume:\s*([-\d.]+)\s*dB', line)
                if match:
                    max_volume = float(match.group(1))
            if 'mean_volume:' in line:
                match = re.search(r'mean_volume:\s*([-\d.]+)\s*dB', line)
                if match:
                    mean_volume = float(match.group(1))

        if max_volume < -50:
            return "silent"
        # Has audio with energy — try transcription (Groq is fast enough)
        return "speech"
    except Exception:
        return "speech"  # Default to speech if analysis fails


def extract_audio(video_path: Path, audio_path: Path, audio_type: str = None) -> bool:
    """Extract audio from video using ffmpeg."""
    if audio_type is None:
        audio_type = analyze_audio(video_path)
    if audio_type == "silent":
        print("[INFO] Audio is silent, skipping extraction", file=sys.stderr)
        return False
    try:
        subprocess.run(
            [FFMPEG, "-i", str(video_path), "-vn", "-acodec", "pcm_s16le",
             "-ar", "16000", "-ac", "1", str(audio_path), "-y"],
            capture_output=True, check=True, timeout=120,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"[WARN] ffmpeg audio extraction failed: {e}", file=sys.stderr)
        if hasattr(e, 'stderr') and e.stderr:
            print(f"[WARN] ffmpeg stderr: {e.stderr.decode('utf-8', errors='replace')}", file=sys.stderr)
        return False


def _score_frame(frame_path: str) -> float:
    """Score a frame's information density (0.0 - 1.0)."""
    try:
        import numpy as np
        from PIL import Image

        img = Image.open(frame_path)
        gray = np.array(img.convert('L'), dtype=np.float64)
        h, w = gray.shape

        # A: Edge density (Sobel-like)
        grad_y = np.gradient(gray, axis=0)
        grad_x = np.gradient(gray, axis=1)
        edge_mag = np.sqrt(grad_x**2 + grad_y**2)
        edge_density = min(np.mean(edge_mag > 20) * 3, 1.0)

        # B: Histogram variance
        hist = np.array(img.histogram(), dtype=np.float64)
        # 768 values: 256 per R/G/B channel
        channel_vars = [np.var(hist[i*256:(i+1)*256]) for i in range(3)]
        hist_var = min(np.mean(channel_vars) / 10000, 1.0)

        # C: Color diversity
        arr = np.array(img)
        quantized = arr // 32
        unique_colors = len(np.unique(quantized.reshape(-1, 3), axis=0))
        color_div = min(unique_colors / 500, 1.0)

        # D: Text region heuristic (3x3 grid)
        text_score = 0.0
        grid_h, grid_w = h // 3, w // 3
        weights = [
            [1.0, 1.0, 1.0],   # top row
            [1.0, 1.0, 1.0],   # middle row
            [1.5, 2.0, 1.5],   # bottom row (subtitle zone)
        ]
        for gi in range(3):
            for gj in range(3):
                region = gray[gi*grid_h:(gi+1)*grid_h, gj*grid_w:(gj+1)*grid_w]
                if region.size == 0:
                    continue
                local_std = np.std(region)
                local_edges = np.mean(np.abs(np.gradient(region.astype(np.float64))) > 15)
                if local_std > 30 and local_edges > 0.05:
                    text_score += weights[gi][gj]
        text_score = min(text_score / 8.0, 1.0)

        return 0.30 * edge_density + 0.25 * hist_var + 0.15 * color_div + 0.30 * text_score
    except Exception:
        return 0.0


def _compute_phash(frame_path: str):
    """Compute perceptual hash (1024-bit binary)."""
    import numpy as np
    from PIL import Image
    img = Image.open(frame_path).convert('L').resize((32, 32))
    arr = np.array(img, dtype=np.float64)
    mean = arr.mean()
    return (arr > mean).flatten()


def _frame_diff(path_a: str, path_b: str) -> float:
    """Compute L1 distance between two frames (resized to 64x64)."""
    import numpy as np
    from PIL import Image
    a = np.array(Image.open(path_a).convert('L').resize((64, 64)), dtype=np.float64)
    b = np.array(Image.open(path_b).convert('L').resize((64, 64)), dtype=np.float64)
    return float(np.mean(np.abs(a - b)))


def _is_text_frame(frame_path: str) -> bool:
    """Check if frame contains text (horizontal edge coherence)."""
    try:
        import numpy as np
        from PIL import Image
        gray = np.array(Image.open(frame_path).convert('L'), dtype=np.float64)
        grad_y = np.gradient(gray, axis=0)
        grad_x = np.gradient(gray, axis=1)
        h_edges = np.mean(np.abs(grad_x) > 15)
        v_edges = np.mean(np.abs(grad_y) > 15)
        # Text has strong horizontal edges relative to vertical
        return h_edges > 0.03 and (h_edges / max(v_edges, 0.001)) > 1.2
    except Exception:
        return False


def smart_extract_frames(video_path: Path, frames_dir: Path, duration_ms: int,
                         interval_hint: int = 10) -> list[str]:
    """6-phase smart frame extraction: scene detection → adaptive sampling → scoring → dedup → text boost → selection."""
    import numpy as np
    from PIL import Image

    frames_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = frames_dir / "raw"
    raw_dir.mkdir(exist_ok=True)
    duration_s = duration_ms / 1000 if duration_ms > 0 else 60
    # interval_hint affects max_frames: smaller hint = more frames needed (no transcript)
    max_frames = min(30, max(10, int(duration_s / max(interval_hint, 1))))

    # Phase 1: Scene boundary detection
    print("[INFO] Phase 1: Detecting scene boundaries...", file=sys.stderr)
    scene_timestamps = [0.0]
    try:
        result = subprocess.run(
            [FFMPEG, "-i", str(video_path),
             "-vf", "select='gt(scene\\,0.3)',showinfo",
             "-vsync", "vfr", "-q:v", "2",
             str(raw_dir / "scene_%04d.jpg"), "-y"],
            capture_output=True, text=True, timeout=300,
        )
        for line in result.stderr.split('\n'):
            match = re.search(r'pts_time:([\d.]+)', line)
            if match:
                ts = float(match.group(1))
                if ts > 0:
                    scene_timestamps.append(ts)
    except Exception as e:
        print(f"[WARN] Scene detection failed: {e}", file=sys.stderr)

    scene_timestamps.append(duration_s)
    scene_timestamps = sorted(set(scene_timestamps))

    # Fallback: if too few scenes, use uniform sampling
    if len(scene_timestamps) < 3:
        print("[INFO] Few scenes detected, using uniform sampling", file=sys.stderr)
        interval = max(duration_s / 20, 1)
        timestamps = [i * interval for i in range(int(duration_s / interval) + 1)]
    else:
        # Phase 2: Adaptive candidate extraction
        print(f"[INFO] Phase 2: Extracting candidates from {len(scene_timestamps)-1} scenes...", file=sys.stderr)
        timestamps = []
        for i in range(len(scene_timestamps) - 1):
            start, end = scene_timestamps[i], scene_timestamps[i+1]
            scene_dur = end - start
            if scene_dur <= 1:
                n_frames = 1
            elif scene_dur <= 3:
                n_frames = min(3, max(2, int(scene_dur)))
            elif scene_dur <= 10:
                n_frames = min(5, max(3, int(scene_dur / 2)))
            else:
                n_frames = 5

            for j in range(n_frames):
                ts = start + (j / max(n_frames - 1, 1)) * scene_dur
                timestamps.append(min(ts, duration_s - 0.1))

    # Extract candidate frames
    candidates = []
    for idx, ts in enumerate(timestamps):
        out_path = raw_dir / f"candidate_{idx:04d}.jpg"
        try:
            subprocess.run(
                [FFMPEG, "-ss", f"{ts:.3f}", "-i", str(video_path),
                 "-frames:v", "1", "-q:v", "2", str(out_path), "-y"],
                capture_output=True, timeout=30,
            )
            if out_path.exists() and out_path.stat().st_size > 0:
                candidates.append((ts, str(out_path)))
        except Exception:
            continue

    print(f"[INFO] Extracted {len(candidates)} candidate frames", file=sys.stderr)

    if not candidates:
        return []

    # Phase 3: Information density scoring
    print("[INFO] Phase 3: Scoring frames...", file=sys.stderr)
    scored = []
    for ts, path in candidates:
        score = _score_frame(path)
        scored.append((ts, path, score))

    # Phase 4: Deduplication
    print("[INFO] Phase 4: Deduplicating...", file=sys.stderr)
    # Stage A: Remove consecutive near-duplicates
    deduped = [scored[0]]
    for i in range(1, len(scored)):
        ts_cur, path_cur, score_cur = scored[i]
        ts_prev, path_prev, score_prev = deduped[-1]
        if ts_cur - ts_prev < 0.5:
            try:
                diff = _frame_diff(path_prev, path_cur)
                if diff >= 5.0:
                    deduped.append(scored[i])
                elif score_cur > score_prev:
                    deduped[-1] = scored[i]
            except Exception:
                deduped.append(scored[i])
        else:
            deduped.append(scored[i])

    # Stage B: Perceptual hash dedup
    if len(deduped) > 1:
        phashes = [(_compute_phash(p), ts, p, s) for ts, p, s in deduped]
        final_deduped = [phashes[0]]
        for i in range(1, len(phashes)):
            h_cur, ts_cur, p_cur, s_cur = phashes[i]
            is_dup = False
            for h_prev, ts_prev, p_prev, s_prev in final_deduped:
                hamming = int(np.sum(h_cur != h_prev))
                if hamming < 50:
                    if s_cur > s_prev:
                        final_deduped = [x for x in final_deduped if x[2] != p_prev]
                        final_deduped.append(phashes[i])
                    is_dup = True
                    break
            if not is_dup:
                final_deduped.append(phashes[i])
        deduped = [(ts, p, s) for _, ts, p, s in final_deduped]

    print(f"[INFO] After dedup: {len(deduped)} frames", file=sys.stderr)

    # Phase 5: Text frame boosting
    print("[INFO] Phase 5: Boosting text frames...", file=sys.stderr)
    boosted = []
    for ts, path, score in deduped:
        if _is_text_frame(path):
            score = min(score + 0.15, 1.0)
        boosted.append((ts, path, score))

    # Phase 6: Priority selection with temporal spacing
    print("[INFO] Phase 6: Selecting top frames...", file=sys.stderr)
    boosted.sort(key=lambda x: x[2], reverse=True)
    min_gap = duration_s / max_frames
    selected = []
    for ts, path, score in boosted:
        if len(selected) >= max_frames:
            break
        # High-score frames get relaxed spacing
        required_gap = 0.5 if score > 0.8 else min_gap
        too_close = any(abs(ts - s_ts) < required_gap for s_ts, _, _ in selected)
        if not too_close:
            selected.append((ts, path, score))

    # Post-process: fill large gaps
    selected.sort(key=lambda x: x[0])
    if len(selected) >= 2:
        filled = [selected[0]]
        for i in range(1, len(selected)):
            prev_ts = filled[-1][0]
            cur_ts = selected[i][0]
            gap = cur_ts - prev_ts
            if gap > 3 * min_gap:
                # Find best unselected frame in the gap
                candidates_in_gap = [
                    (ts, p, s) for ts, p, s in boosted
                    if prev_ts < ts < cur_ts and
                    not any(abs(ts - s_ts) < min_gap for s_ts, _, _ in filled)
                ]
                if candidates_in_gap:
                    best = max(candidates_in_gap, key=lambda x: x[2])
                    filled.append(best)
            filled.append(selected[i])
        selected = filled

    # Fallback: ensure minimum frames
    if len(selected) < 5:
        print("[INFO] Few frames selected, supplementing with uniform sampling", file=sys.stderr)
        interval = max(duration_s / 10, 1)
        for i in range(int(duration_s / interval) + 1):
            ts = i * interval
            if ts >= duration_s:
                break
            too_close = any(abs(ts - s_ts) < min_gap for s_ts, _, _ in selected)
            if not too_close and len(selected) < 5:
                out_path = raw_dir / f"supplement_{i:04d}.jpg"
                try:
                    subprocess.run(
                        [FFMPEG, "-ss", f"{ts:.3f}", "-i", str(video_path),
                         "-frames:v", "1", "-q:v", "2", str(out_path), "-y"],
                        capture_output=True, timeout=30,
                    )
                    if out_path.exists():
                        selected.append((ts, str(out_path), 0.0))
                except Exception:
                    continue

    # Sort chronologically and return paths
    selected.sort(key=lambda x: x[0])
    result_paths = [p for _, p, _ in selected]

    # Move final frames to frames_dir with clean naming
    final_frames = []
    for i, src_path in enumerate(result_frames := result_paths):
        dst = frames_dir / f"frame_{i+1:03d}.jpg"
        shutil.copy2(src_path, dst)
        final_frames.append(str(dst))

    # Cleanup raw directory
    shutil.rmtree(raw_dir, ignore_errors=True)

    print(f"[INFO] Final: {len(final_frames)} frames selected", file=sys.stderr)
    return final_frames


def _transcribe_groq(audio_path: Path) -> str | None:
    """Transcribe via Groq Whisper API (fastest, cheapest, free tier)."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return None
    try:
        from openai import OpenAI
        client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=api_key)
        with open(audio_path, "rb") as f:
            result = client.audio.transcriptions.create(
                model="whisper-large-v3-turbo", file=f, language="zh"
            )
        print("[INFO] Transcribed via Groq Whisper", file=sys.stderr)
        return result.text
    except Exception as e:
        print(f"[INFO] Groq failed: {e}", file=sys.stderr)
        return None


def _transcribe_gemini(audio_path: Path) -> str | None:
    """Transcribe via Gemini API (free tier, good Chinese)."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key)
        # Read audio file
        with open(audio_path, "rb") as f:
            audio_bytes = f.read()
        # Determine mime type
        suffix = audio_path.suffix.lower()
        mime_map = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                    ".ogg": "audio/ogg", ".flac": "audio/flac"}
        mime = mime_map.get(suffix, "audio/wav")
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                "请将这段音频内容完整转录为中文文字，只输出转录内容，不要添加任何解释。",
                types.Part.from_bytes(data=audio_bytes, mime_type=mime),
            ],
        )
        print("[INFO] Transcribed via Gemini API", file=sys.stderr)
        return response.text
    except Exception as e:
        print(f"[INFO] Gemini failed: {e}", file=sys.stderr)
        return None


def _transcribe_openai(audio_path: Path) -> str | None:
    """Transcribe via OpenAI Whisper API."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        with open(audio_path, "rb") as f:
            result = client.audio.transcriptions.create(
                model="whisper-1", file=f, language="zh"
            )
        print("[INFO] Transcribed via OpenAI Whisper", file=sys.stderr)
        return result.text
    except Exception as e:
        print(f"[INFO] OpenAI failed: {e}", file=sys.stderr)
        return None


def _transcribe_azure(audio_path: Path) -> str | None:
    """Transcribe via Azure Speech Services (best Chinese accuracy)."""
    api_key = os.environ.get("AZURE_SPEECH_KEY")
    region = os.environ.get("AZURE_SPEECH_REGION", "eastasia")
    if not api_key:
        return None
    try:
        import azure.cognitiveservices.speech as speechsdk
        speech_config = speechsdk.SpeechConfig(subscription=api_key, region=region)
        speech_config.speech_recognition_language = "zh-CN"
        audio_config = speechsdk.AudioConfig(filename=str(audio_path))
        recognizer = speechsdk.SpeechRecognizer(speech_config, audio_config)
        result = recognizer.recognize_once()
        print("[INFO] Transcribed via Azure Speech", file=sys.stderr)
        return result.text
    except Exception as e:
        print(f"[INFO] Azure failed: {e}", file=sys.stderr)
        return None


def _transcribe_local_whisper(audio_path: Path) -> str | None:
    """Transcribe via local faster-whisper (offline, no API key needed)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None

    for device, compute_type in [("cuda", "int8"), ("cpu", "int8")]:
        try:
            model = WhisperModel("large-v3", device=device, compute_type=compute_type)
            print(f"[INFO] Transcribing via local Whisper ({device})...", file=sys.stderr)
            segments, info = model.transcribe(
                str(audio_path), language="zh", vad_filter=True,
                condition_on_previous_text=False, no_speech_threshold=0.6,
            )
            lines = [seg.text.strip() for seg in segments if seg.avg_logprob >= -1.0]
            return "\n".join(lines)
        except Exception as e:
            print(f"[INFO] Local Whisper {device} failed: {e}", file=sys.stderr)
    return None


def _transcribe_claude(audio_path: Path) -> str | None:
    """Transcribe via Claude API (multimodal audio understanding)."""
    api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
    base_url = os.environ.get("ANTHROPIC_BASE_URL")
    if not api_key:
        return None
    try:
        import anthropic
        import base64
        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        client = anthropic.Anthropic(**kwargs)
        # Read audio and encode to base64
        with open(audio_path, "rb") as f:
            audio_bytes = f.read()
        audio_b64 = base64.standard_b64encode(audio_bytes).decode("utf-8")
        # Determine media type
        suffix = audio_path.suffix.lower()
        media_map = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                     ".ogg": "audio/ogg", ".flac": "audio/flac"}
        media_type = media_map.get(suffix, "audio/wav")
        model = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-6-20250514")
        response = client.messages.create(
            model=model,
            max_tokens=4096,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "audio", "source": {"type": "base64", "media_type": media_type, "data": audio_b64}},
                    {"type": "text", "text": "请将这段音频内容完整转录为中文文字。只输出转录内容，不要添加任何解释或格式。"},
                ],
            }],
        )
        print("[INFO] Transcribed via Claude API", file=sys.stderr)
        return response.content[0].text
    except Exception as e:
        print(f"[INFO] Claude API failed: {e}", file=sys.stderr)
        return None


# Backend priority: fastest/cheapest first. Local Whisper removed (too slow on CPU).
STT_BACKENDS = [
    ("Groq Whisper", _transcribe_groq),
    ("Claude API", _transcribe_claude),
    ("Gemini API", _transcribe_gemini),
    ("OpenAI Whisper", _transcribe_openai),
    ("Azure Speech", _transcribe_azure),
]


def transcribe_audio(audio_path: Path) -> str:
    """Transcribe audio using multiple backends with automatic fallback."""
    for name, backend in STT_BACKENDS:
        result = backend(audio_path)
        if result:
            return result
    return "[ERROR] All transcription backends failed. Set at least one API key: GROQ_API_KEY, GEMINI_API_KEY, OPENAI_API_KEY, or AZURE_SPEECH_KEY"


def cleanup_raw_files(cache_dir: Path):
    """Delete raw video and audio files, keep transcript and frames."""
    for pattern in ["video.mp4", "audio.wav", "*.mp4", "*.wav"]:
        for f in cache_dir.glob(pattern):
            f.unlink(missing_ok=True)


def clean_cache(video_id: str | None = None):
    """Clean cache directory."""
    if video_id:
        target = CACHE_DIR / video_id
        if target.exists():
            shutil.rmtree(target)
            print(f"Cleaned cache for video: {video_id}")
        else:
            print(f"No cache found for video: {video_id}")
    else:
        if CACHE_DIR.exists():
            shutil.rmtree(CACHE_DIR)
            print("Cleaned all cache.")
        else:
            print("No cache to clean.")


def fetch_video_via_api(video_id: str) -> str | None:
    """Fallback: fetch video URL via Douyin web API."""
    api_url = f"https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id={video_id}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
        "Accept": "application/json",
    }
    try:
        resp = requests.get(api_url, headers=headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        detail = data.get("aweme_detail", {})
        video_info = detail.get("video", {})
        play_addr = video_info.get("play_addr", {})
        url_list = play_addr.get("url_list", [])
        if url_list:
            return url_list[0]
    except Exception as e:
        print(f"[WARN] API fallback failed: {e}", file=sys.stderr)
    return None


def process_video(url: str) -> dict:
    """Main processing pipeline."""
    # 1. Resolve short URL
    full_url = resolve_short_url(url)

    # 2. Extract video ID
    video_id = extract_video_id(full_url)
    if not video_id:
        return {"error": f"Could not extract video ID from URL: {url}"}

    print(f"[INFO] Video ID: {video_id}", file=sys.stderr)
    cache_dir = get_cache_dir(video_id)

    # Check if already processed
    transcript_file = cache_dir / "transcript.txt"
    frames_dir = cache_dir / "frames"
    metadata_file = cache_dir / "metadata.json"

    if metadata_file.exists() and (transcript_file.exists() or (cache_dir / "images").exists()):
        print("[INFO] Using cached results", file=sys.stderr)
        with open(metadata_file) as f:
            return json.load(f)

    # 3. Load page with Playwright
    print("[INFO] Loading page with Playwright...", file=sys.stderr)
    canonical_url = f"https://www.douyin.com/video/{video_id}"
    metadata = load_page_with_playwright(canonical_url, video_id)

    result = {
        "video_id": video_id,
        "type": metadata.get("type", "video"),
        "title": metadata.get("title", ""),
        "author": metadata.get("author", ""),
        "description": metadata.get("description", ""),
        "duration": metadata.get("duration", 0),
        "transcript": "",
        "frame_paths": [],
        "image_paths": [],
    }

    if result["type"] == "image":
        # Image carousel post
        print("[INFO] Image carousel post detected", file=sys.stderr)
        images_dir = cache_dir / "images"
        images_dir.mkdir(exist_ok=True)

        for i, img_url in enumerate(metadata.get("image_urls", []), 1):
            dest = images_dir / f"image_{i:03d}.jpg"
            if download_file(img_url, dest, f"image {i}"):
                result["image_paths"].append(str(dest))

    else:
        # Video post
        video_url = metadata.get("video_url", "")

        # Check if URL is a placeholder (e.g., uuu_265.mp4)
        is_placeholder = not video_url or "uuu_265" in video_url or "placeholder" in video_url.lower()

        if is_placeholder or not video_url:
            print("[INFO] Trying API fallback for video URL...", file=sys.stderr)
            api_url = fetch_video_via_api(video_id)
            if api_url:
                video_url = api_url
            elif not video_url:
                result["error"] = "Could not extract video URL. The page may require login or cookies."
                return result

        # Download video
        video_path = cache_dir / "video.mp4"
        print("[INFO] Downloading video...", file=sys.stderr)
        if not download_file(video_url, video_path, "video"):
            result["error"] = "Failed to download video"
            return result

        # Auto-decision: analyze audio to determine strategy
        print("[INFO] Analyzing audio content...", file=sys.stderr)
        audio_type = analyze_audio(video_path)
        print(f"[INFO] Audio type: {audio_type}", file=sys.stderr)

        interval_hint = 10  # Default for speech
        if audio_type == "silent":
            # No audio: skip transcription, use denser frames
            interval_hint = 3
            print("[INFO] Audio is silent, skipping transcription", file=sys.stderr)
        else:
            # Speech detected: transcribe
            audio_path = cache_dir / "audio.wav"
            print("[INFO] Extracting audio...", file=sys.stderr)
            if extract_audio(video_path, audio_path, audio_type=audio_type):
                print("[INFO] Transcribing audio...", file=sys.stderr)
                result["transcript"] = transcribe_audio(audio_path)
                if result["transcript"] and not result["transcript"].startswith("[ERROR]"):
                    with open(transcript_file, "w", encoding="utf-8") as f:
                        f.write(result["transcript"])
            else:
                # Audio extraction failed: increase frame density to compensate
                interval_hint = 3
                print("[INFO] Audio extraction failed, increasing frame density", file=sys.stderr)

        # Smart frame extraction
        print("[INFO] Extracting frames (smart)...", file=sys.stderr)
        result["frame_paths"] = smart_extract_frames(
            video_path, frames_dir, result["duration"], interval_hint=interval_hint
        )

        # Cleanup raw video/audio
        print("[INFO] Cleaning up raw files...", file=sys.stderr)
        cleanup_raw_files(cache_dir)

    # Save metadata
    with open(metadata_file, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    return result


def main():
    parser = argparse.ArgumentParser(description="Douyin Video Reader")
    parser.add_argument("command", help="URL to process, or 'clean'")
    parser.add_argument("video_id", nargs="?", help="Video ID to clean (optional)")
    args, unknown = parser.parse_known_args()

    if args.command == "clean":
        clean_cache(args.video_id)
        return

    # Process video URL
    url = args.command
    if not url.startswith("http"):
        print(f"Error: Invalid URL: {url}", file=sys.stderr)
        sys.exit(1)

    result = process_video(url)
    # Output JSON to stdout for Claude to parse
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
