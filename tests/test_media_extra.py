"""Media fixes: URL normalization, 403 auto-retry, and mp3 delivery."""
from __future__ import annotations

import os
import subprocess
import time

import pytest

from qorvex import media
from qorvex.media import normalize_media_url


def wait_media(job, statuses, timeout=60):
    deadline = time.time() + timeout
    while job.status not in statuses and time.time() < deadline:
        time.sleep(0.05)
    return job.status


def one_webm_part(port):
    """Extract stub: a single audio part delivered as webm (YouTube's opus)."""
    def extract(page_url, net, quality, extra):
        return {
            "title": "Song",
            "parts": [{"id": "a", "url": f"http://127.0.0.1:{port}/locked?ip={net.ip}",
                       "ext": "webm", "headers": {}}],
        }
    return extract


def test_normalize_youtube_urls():
    assert normalize_media_url(
        "https://www.youtube.com/embed/dQw4w9WgXcQ?autoplay=1"
    ) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert normalize_media_url(
        "https://www.youtube.com/shorts/dQw4w9WgXcQ"
    ) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert normalize_media_url(
        "https://www.youtube.com/live/dQw4w9WgXcQ"
    ) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert normalize_media_url("https://youtu.be/dQw4w9WgXcQ") == "https://youtu.be/dQw4w9WgXcQ"
    # player shells with no video id must fail with a human reason, not yt-dlp soup
    with pytest.raises(ValueError, match="video ID"):
        normalize_media_url("https://www.youtube.com/embed?enablejsapi=1&autoplay=0")


def test_media_retries_once_on_403(manager, httpd, monkeypatch):
    """First resolve 403s; the automatic re-resolve with fresh URLs succeeds."""
    calls = {"n": 0}

    def flaky_extract(page_url, net, quality, extra):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("HTTP 403: forbidden")
        return fake_extract(httpd, parts=1)(page_url, net, quality, extra)

    monkeypatch.setattr(media, "_extract", flaky_extract)
    job = manager.add_media("https://example.test/watch?v=1", "best")
    assert wait_media(job, {"done", "error"}) == "done", job.error
    assert calls["n"] >= 2


def test_media_does_not_retry_non_403_errors(manager, httpd, monkeypatch):
    calls = {"n": 0}

    def failing_extract(page_url, net, quality, extra):
        calls["n"] += 1
        raise RuntimeError("unsupported streaming format")

    monkeypatch.setattr(media, "_extract", failing_extract)
    job = manager.add_media("https://example.test/watch?v=1", "best")
    assert wait_media(job, {"done", "error"}) == "error"
    # one resolve round only (one call per network; the suite runs two networks)
    assert calls["n"] == 2


def test_audio_single_part_converts_to_mp3(manager, httpd, monkeypatch):
    """quality='audio' single part: webm input becomes an .mp3 file."""
    monkeypatch.setattr(media, "_extract", one_webm_part(httpd))

    def fake_ffmpeg_run(cmd, **k):
        # ffmpeg "converts" by copying the input to the .mp3 output path
        src = cmd[cmd.index("-i") + 1]
        out = cmd[-1]
        with open(src, "rb") as f, open(out, "wb") as g:
            g.write(f.read())
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(media, "_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(media.subprocess, "run", fake_ffmpeg_run)

    job = manager.add_media("https://example.test/watch?v=1", "audio")
    assert wait_media(job, {"done", "error"}) == "done", job.error
    assert job.name.endswith(".mp3"), job.name
    assert os.path.exists(os.path.join(job.dir, job.name))
    # the webm part must not survive
    assert not any(f.endswith(".webm") for f in os.listdir(job.dir))


def fake_extract(port, parts=1):
    def extract(page_url, net, quality, extra):
        return {
            "title": "My: Video?",
            "parts": [{"id": "v", "url": f"http://127.0.0.1:{port}/locked?ip={net.ip}",
                       "ext": "mp4", "headers": {}}],
        }
    return extract
