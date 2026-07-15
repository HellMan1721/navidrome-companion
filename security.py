from __future__ import annotations

import os
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from fastapi import UploadFile

load_dotenv()


@dataclass(frozen=True)
class AppSettings:
    navidrome_music_folder: str = os.getenv("NAVIDROME_MUSIC_FOLDER", "/tmp/navidrome-music")
    navidrome_url: str = os.getenv("NAVIDROME_URL", "http://localhost:4533")
    subsonic_username: str = os.getenv("SUBSONIC_USERNAME", "admin")
    subsonic_password: str = os.getenv("SUBSONIC_PASSWORD", "admin")
    jwt_secret: str = os.getenv("JWT_SECRET", "change-me")
    cors_origin: str | None = os.getenv("CORS_ORIGIN")
    max_file_size: int = int(os.getenv("MAX_FILE_SIZE", str(500 * 1024 * 1024)))
    max_uploads_per_ten_minutes: int = int(os.getenv("MAX_UPLOADS_PER_HOUR", "10"))


settings = AppSettings()

ALLOWED_EXTENSIONS = {".mp3", ".flac", ".wav", ".ogg"}
ALLOWED_MIME_TYPES = {
    "audio/mpeg",
    "audio/flac",
    "audio/wav",
    "audio/ogg",
    "audio/x-wav",
    "application/octet-stream",
}


class InMemoryRateLimiter:
    def __init__(self, window_seconds: int = 600, max_requests: int = 10) -> None:
        self.window_seconds = window_seconds
        self.max_requests = max_requests
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    async def allow(self, user: str) -> bool:
        now = time.time()
        bucket = self._buckets[user]
        while bucket and now - bucket[0] > self.window_seconds:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True


RATE_LIMITER = InMemoryRateLimiter(
    window_seconds=600,
    max_requests=settings.max_uploads_per_ten_minutes,
)


async def ensure_music_folder(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if not folder.exists() or not folder.is_dir():
        raise RuntimeError(f"Music folder is not accessible: {folder}")


def sanitize_filename(filename: str) -> str:
    candidate = Path(filename).name
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", candidate)
    safe_name = safe_name.strip().strip("._")
    if not safe_name:
        safe_name = "uploaded_audio"
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        safe_name = f"{safe_name}.mp3"
    return safe_name


def validate_extension(filename: str) -> bool:
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def validate_file_size(size_bytes: int | None) -> None:
    if size_bytes is None:
        return
    if size_bytes > settings.max_file_size:
        raise ValueError("File is too large")


def validate_mime_type(mime_type: str) -> bool:
    return mime_type.lower() in ALLOWED_MIME_TYPES
