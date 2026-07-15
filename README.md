# Navidrome Companion

Простое FastAPI приложение для загрузки музыки в папку Navidrome и скачивания треков из YouTube.

## Запуск

1. Создайте `.env` из `.env.example`.
2. Установите зависимости:

```bash
python -m pip install -r requirements.txt
```

3. Запустите сервер:

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

## API

### Авторизация

```bash
curl -X POST http://localhost:8000/api/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin"}'
```

### Загрузка файла

```bash
curl -X POST http://localhost:8000/api/upload \
  -H "Authorization: Bearer <JWT>" \
  -F "file=@/path/to/song.mp3"
```

### Скачивание YouTube

```bash
curl -X POST "http://localhost:8000/api/download-youtube?url=https://www.youtube.com/watch?v=dQw4w9WgXcQ" \
  -H "Authorization: Bearer <JWT>"
```

### Проверка статуса

```bash
curl http://localhost:8000/api/download-status/<task_id> \
  -H "Authorization: Bearer <JWT>"
```

## Ограничения

- Файлы только: `.mp3`, `.flac`, `.wav`, `.ogg`
- Максимум: `500MB` на файл
- Rate limiting: `10` запросов на `10 минут` на пользователя
