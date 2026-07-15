from __future__ import annotations

import logging
from pathlib import Path

from fastapi import UploadFile

from security import settings

logger = logging.getLogger("navidrome-companion")


async def save_uploaded_file(file: UploadFile, filename: str) -> tuple[Path, bool]:
    music_folder = Path(settings.navidrome_music_folder)
    music_folder.mkdir(parents=True, exist_ok=True)

    duplicate = False
    path = music_folder / filename
    if path.exists():
        duplicate = True

    counter = 1
    original_name = path
    while path.exists():
        stem = original_name.stem
        suffix = original_name.suffix
        path = music_folder / f"{stem}_{counter}{suffix}"
        counter += 1

    total = 0
    with path.open("wb") as handle:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > settings.max_file_size:
                handle.close()
                path.unlink(missing_ok=True)
                raise ValueError("File is too large")
            handle.write(chunk)

    logger.info("Uploaded file %s (duplicate=%s)", path, duplicate)
    return path, duplicate
