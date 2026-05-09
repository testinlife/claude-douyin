---
name: douyin
description: Use when the user shares a Douyin (抖音) video URL (douyin.com or v.douyin.com) and wants to see its content, or when asked to transcribe, summarize, or analyze a Douyin video.
---

# Douyin Video Reader

## Overview
Downloads Douyin videos, auto-detects audio content (speech/music/silence), transcribes speech via multiple backends, and extracts key frames using scene detection + information density scoring. Fully automatic — no manual flags needed.

## When to Use
- User pastes a Douyin URL (`douyin.com/video/...`, `v.douyin.com/...`)
- User asks "what's in this video?" with a Douyin link
- User wants to reference content from a Douyin video
- User asks to transcribe or summarize a Douyin video

## When NOT to Use
- Non-Douyin URLs (TikTok, Bilibili, etc.) — different tools needed
- User wants to download video for offline playback (use yt-dlp directly)
- User wants to edit the video itself

## Quick Reference

| Command | Action |
|---------|--------|
| `/douyin <url>` | Auto-detect content, transcribe if speech, extract smart frames |
| `/douyin clean` | Clear all cached videos and frames |
| `/douyin clean <id>` | Clear specific video cache |

## Auto-Decision Engine

The script automatically analyzes audio content and chooses the optimal strategy:

| Audio Type | Transcription | Frame Density | Behavior |
|------------|--------------|---------------|----------|
| **speech** | Yes | Normal (every ~10s) | Full transcription + smart frame extraction |
| **music** | No | Dense (every ~5s) | Visual-only, more frames to capture content |
| **silent** | No | Very dense (every ~3s) | Pure visual analysis, maximum frame coverage |

## Smart Frame Extraction (6-Phase Algorithm)

1. **Scene Detection**: ffmpeg detects scene boundaries (threshold 0.3)
2. **Adaptive Sampling**: Denser in high-motion scenes, sparser in static scenes
3. **Information Scoring**: Each frame scored on edge density, histogram variance, color diversity, text regions
4. **Deduplication**: Removes near-duplicates (pixel diff + perceptual hashing)
5. **Text Boosting**: Frames with on-screen text get score boost
6. **Temporal Selection**: Max 30 frames, balanced across full video timeline

## Transcription Backends (auto-fallback chain)

| Priority | Backend | Env Var | Free Tier | Speed |
|----------|---------|---------|-----------|-------|
| 1 | Groq Whisper | `GROQ_API_KEY` | Yes (no card) | Fastest |
| 2 | Claude API | `ANTHROPIC_API_KEY` | No | Fast |
| 3 | Gemini API | `GEMINI_API_KEY` | Yes (generous) | Fast |
| 4 | OpenAI Whisper | `OPENAI_API_KEY` | $5 credit | Fast |
| 5 | Azure Speech | `AZURE_SPEECH_KEY` | 5 hrs/month | Fast |

**Recommended:** Set `GROQ_API_KEY` (free, from console.groq.com).

## Dependencies
- `playwright`, `requests`, `numpy`, `Pillow` (pip)
- `openai` (for Groq/OpenAI), `anthropic` (for Claude), `google-genai` (for Gemini) — optional per backend
- Playwright Chromium: `playwright install chromium`
- `ffmpeg` in PATH

## Cache Management
- Cached at: `~/.claude/skills/douyin/cache/<video_id>/`
- Raw video deleted after processing (keeps transcript + frames)
- Use `/douyin clean` to free disk space when done
