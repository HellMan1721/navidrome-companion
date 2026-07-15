from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

import yt_dlp

from security import settings

logger = logging.getLogger("navidrome-companion")

queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
job_store: dict[str, dict[str, Any]] = {}


async def enqueue_youtube_download(url: str, user: str) -> str:
    task_id = str(uuid.uuid4())
    job_store[task_id] = {
        "task_id": task_id,
        "status": "queued",
        "url": url,
        "user": user,
        "progress": 0,
    }
    await queue.put({"task_id": task_id, "url": url, "user": user})
    logger.info("Queued YouTube download task %s for user %s", task_id, user)
    return task_id


def get_download_status(task_id: str) -> dict[str, Any] | None:
    return job_store.get(task_id)


async def start_youtube_worker() -> None:
    while True:
        item = await queue.get()
        task_id = item["task_id"]
        try:
            job_store[task_id]["status"] = "downloading"
            job_store[task_id]["progress"] = 10
            await asyncio.to_thread(_download_audio, item["url"], task_id)
            job_store[task_id]["status"] = "completed"
            job_store[task_id]["progress"] = 100
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed youtube download %s", task_id)
            job_store[task_id]["status"] = "failed"
            job_store[task_id]["progress"] = 0
            job_store[task_id]["error"] = str(exc)
        finally:
            queue.task_done()


def _download_audio(url: str, task_id: str) -> None:
    output_dir = Path(settings.navidrome_music_folder)
    output_dir.mkdir(parents=True, exist_ok=True)
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": str(output_dir / "%(title)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as downloader:
        info = downloader.extract_info(url, download=False)
        title = info.get("title", "youtube_audio")
        sanitized_title = "".join(ch for ch in title if ch.isalnum() or ch in " ._-" ).strip()
        if not sanitized_title:
            sanitized_title = "youtube_audio"

        ydl_opts["outtmpl"] = str(output_dir / f"{sanitized_title}.%(ext)s")
        with yt_dlp.YoutubeDL(ydl_opts) as downloader2:
            downloader2.download([url])

    job_store[task_id]["progress"] = 100
