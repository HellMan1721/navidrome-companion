from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from auth import create_token, require_auth
from models import LoginRequest, LoginResponse, UploadResponse
from security import ALLOWED_EXTENSIONS, RATE_LIMITER, ensure_music_folder, sanitize_filename, settings, validate_extension, validate_mime_type
from upload_handler import save_uploaded_file
from youtube_handler import enqueue_youtube_download, get_download_status, start_youtube_worker

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("navidrome-companion")


def _subsonic_params() -> dict[str, str]:
    return {
        "u": settings.subsonic_username,
        "p": settings.subsonic_password,
        "v": "1.16.1",
        "c": "navidrome-companion",
        "f": "json",
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    music_folder = Path(settings.navidrome_music_folder)
    await ensure_music_folder(music_folder)
    logger.info("Starting background YouTube worker")
    worker_task = asyncio.create_task(start_youtube_worker())
    app.state.worker_task = worker_task
    try:
        yield
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            logger.info("YouTube worker stopped")


app = FastAPI(title="Navidrome Companion", lifespan=lifespan)

allowed_origins = ["http://localhost", "http://127.0.0.1", "http://localhost:3000"]
if settings.cors_origin:
    allowed_origins.append(settings.cors_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="frontend", html=True), name="static")


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/static/index.html")


@app.post("/api/login", response_model=LoginResponse)
async def login(payload: LoginRequest) -> JSONResponse:
    if payload.username != settings.subsonic_username or payload.password != settings.subsonic_password:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_token(payload.username)
    response = JSONResponse(content=LoginResponse(access_token=token, token_type="bearer").model_dump())
    response.set_cookie(key="access_token", value=token, httponly=True, samesite="lax", path="/")
    return response


@app.post("/api/upload", response_model=UploadResponse)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    current_user: str = Depends(require_auth),
):
    if not validate_extension(file.filename or ""):
        raise HTTPException(status_code=400, detail="Unsupported file type")

    if not validate_mime_type(file.content_type or ""):
        raise HTTPException(status_code=400, detail="Unsupported MIME type")

    if not await RATE_LIMITER.allow(current_user):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    sanitized_name = sanitize_filename(file.filename or "file")
    try:
        saved_path, duplicate = await save_uploaded_file(file, sanitized_name)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return UploadResponse(status="duplicate" if duplicate else "success", path=str(saved_path), filename=sanitized_name)


@app.post("/api/download-youtube")
async def download_youtube(
    request: Request,
    url: str,
    current_user: str = Depends(require_auth),
):
    if not await RATE_LIMITER.allow(current_user):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    if not re.match(r"^(https?://)?(www\.)?(youtube\.com|youtu\.be)/.+", url):
        raise HTTPException(status_code=400, detail="Invalid YouTube URL")

    task_id = await enqueue_youtube_download(url=url, user=current_user)
    return {"task_id": task_id, "status": "queued"}


@app.get("/api/download-status/{task_id}")
async def download_status(task_id: str, current_user: str = Depends(require_auth)):
    status = get_download_status(task_id)
    if not status:
        raise HTTPException(status_code=404, detail="Task not found")
    return status


@app.get("/api/health")
async def health() -> dict[str, str]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(settings.navidrome_url)
            return {"status": "ok", "navidrome": "reachable" if response.status_code < 500 else "error"}
        except httpx.HTTPError:
            return {"status": "ok", "navidrome": "unreachable"}


@app.get("/api/library")
async def library(current_user: str = Depends(require_auth)) -> dict[str, object]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        section_types = {
            "newest": "newest",
            "recent": "recent",
            "frequent": "frequent",
            "byArtist": "alphabeticalByArtist",
        }
        sections: dict[str, list[dict[str, object]]] = {}

        for section_name, section_type in section_types.items():
            try:
                response = await client.get(
                    f"{settings.navidrome_url.rstrip('/')}/rest/getAlbumList2",
                    params={**_subsonic_params(), "type": section_type},
                )
                response.raise_for_status()
                payload = response.json()
                album_items = payload.get("subsonic-response", {}).get("albumList2", {}).get("album", [])
            except (httpx.HTTPError, ValueError):
                album_items = []

            sections[section_name] = [
                {
                    "id": str(album.get("id", "")),
                    "name": str(album.get("name", "Unknown album")),
                    "artist": str(album.get("artist", "Unknown artist")),
                    "coverArt": str(album.get("coverArt", "")),
                    "songCount": int(album.get("songCount", 0) or 0),
                }
                for album in album_items
            ]

        try:
            playlists_response = await client.get(
                f"{settings.navidrome_url.rstrip('/')}/rest/getPlaylists",
                params=_subsonic_params(),
            )
            playlists_response.raise_for_status()
            playlists_payload = playlists_response.json()
            playlists_data = playlists_payload.get("subsonic-response", {}).get("playlists", {}).get("playlist", [])
        except (httpx.HTTPError, ValueError):
            playlists_data = []

        try:
            random_response = await client.get(
                f"{settings.navidrome_url.rstrip('/')}/rest/getRandomSongs",
                params=_subsonic_params(),
            )
            random_response.raise_for_status()
            random_payload = random_response.json()
            songs = random_payload.get("subsonic-response", {}).get("randomSongs", {}).get("song", [])
        except (httpx.HTTPError, ValueError):
            songs = []

    tracks: list[dict[str, str]] = []
    for song in songs:
        track_id = song.get("id", "")
        title = song.get("title", "Unknown")
        artist = song.get("artist", "Unknown artist")
        album = song.get("album", "Unknown album")
        tracks.append(
            {
                "id": str(track_id),
                "title": str(title),
                "artist": str(artist),
                "album": str(album),
                "filename": str(song.get("path", title)),
                "src": f"/api/stream?id={quote(str(track_id))}",
            }
        )

    albums: list[dict[str, object]] = []
    for album in sections.get("newest", []):
        albums.append(album)

    playlists: list[dict[str, object]] = []
    for playlist in playlists_data:
        playlists.append(
            {
                "id": str(playlist.get("id", "")),
                "name": str(playlist.get("name", "Untitled playlist")),
                "comment": str(playlist.get("comment", "")),
                "songCount": int(playlist.get("songCount", 0) or 0),
            }
        )

    return {"tracks": tracks, "albums": albums, "playlists": playlists, "sections": sections}


@app.get("/api/album/{album_id}")
async def get_album(album_id: str, current_user: str = Depends(require_auth)) -> dict[str, object]:
    async with httpx.AsyncClient(timeout=12.0) as client:
        response = await client.get(
            f"{settings.navidrome_url.rstrip('/')}/rest/getAlbum",
            params={**_subsonic_params(), "id": album_id},
        )
        response.raise_for_status()
        payload = response.json()
        album = payload.get("subsonic-response", {}).get("album", {})

    tracks: list[dict[str, str]] = []
    for song in album.get("song", []):
        track_id = song.get("id", "")
        tracks.append(
            {
                "id": str(track_id),
                "title": str(song.get("title", "Unknown")),
                "artist": str(song.get("artist", "Unknown artist")),
                "album": str(album.get("name", "Unknown album")),
                "filename": str(song.get("path", song.get("title", track_id))),
                "src": f"/api/stream?id={quote(str(track_id))}",
            }
        )

    return {
        "album": {
            "id": str(album.get("id", "")),
            "name": str(album.get("name", "Unknown album")),
            "artist": str(album.get("artist", "Unknown artist")),
            "coverArt": str(album.get("coverArt", "")),
            "songCount": int(album.get("songCount", 0) or 0),
        },
        "tracks": tracks,
    }


@app.get("/api/cover/{cover_id}")
async def cover(cover_id: str, current_user: str = Depends(require_auth)) -> StreamingResponse:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        response = await client.get(
            f"{settings.navidrome_url.rstrip('/')}/rest/getCoverArt",
            params={**_subsonic_params(), "id": cover_id},
        )
        response.raise_for_status()
        return StreamingResponse(
            response.aiter_bytes(),
            media_type=response.headers.get("content-type", "image/jpeg"),
        )


@app.api_route("/api/stream", methods=["GET", "HEAD"], response_model=None)
async def stream(id: str | None = None, path: str | None = None, current_user: str = Depends(require_auth)):
    if id:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            url = f"{settings.navidrome_url.rstrip('/')}/rest/stream"
            response = await client.get(url, params={**_subsonic_params(), "id": id})
            response.raise_for_status()
            return StreamingResponse(
                response.aiter_bytes(),
                media_type=response.headers.get("content-type", "audio/mpeg"),
                headers={"Content-Disposition": f'inline; filename="{id}.mp3"'},
            )

    if path:
        target = Path(path).resolve()
        library_root = Path(settings.navidrome_music_folder).resolve()
        if library_root not in target.parents and target != library_root:
            raise HTTPException(status_code=403, detail="Path traversal blocked")
        if not target.is_file() or target.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=404, detail="Track not found")
        return FileResponse(target, media_type="audio/mpeg", filename=target.name)

    raise HTTPException(status_code=400, detail="Missing stream id or path")


@app.get("/api/navidrome-status")
async def navidrome_status() -> dict[str, str | bool | int]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(settings.navidrome_url)
            return {
                "configured": True,
                "reachable": response.status_code < 500,
                "url": settings.navidrome_url,
                "status_code": response.status_code,
            }
        except httpx.HTTPError as exc:
            return {
                "configured": True,
                "reachable": False,
                "url": settings.navidrome_url,
                "status_code": 0,
                "error": str(exc),
            }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
