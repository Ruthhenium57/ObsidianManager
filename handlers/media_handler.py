"""
Обработчик добавления фильмов и сериалов (add_media).
Поиск через API Кинопоиска (kinopoisk.dev).
"""
import os
import time
from utils import http_client
import logging

from config import get_kinopoisk_key, get_tmdb_key, get_vault_path, get_proxy
from handler_registry import register

logger = logging.getLogger(__name__)


@register("add_media")
def handle_add_media(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Ищет фильм/сериал в API Кинопоиска и создаёт .md заметку.
    
    Возвращает (success, result_message).
    """
    title = data.get("title", "")
    media_type = data.get("media_type", "movie")
    user_rating = data.get("rating", 9)
    user_review = data.get("review", "")
    status = data.get("status", "Завершено")

    if not title:
        return False, "Название не указано."

    success, result = create_media_note(title, media_type, user_rating, user_review, status)
    if success:
        return True, f"Movies/{result}"
    else:
        return False, result


def create_media_note(title: str, media_type: str, user_rating, user_review: str, status: str) -> tuple[bool, str]:
    """Создаёт .md файл фильма/сериала с данными из TMDB (или Кинопоиска)."""
    tmdb_key = get_tmdb_key()
    proxies = get_proxy()

    rus_name, eng_name, year, overview = title, "", "????", "Описание отсутствует."
    poster_url, trailer_url = "", ""
    genres = []
    tmdb_rating = 0.0
    # 1. Поиск в Кинопоиске для основных метаданных (постер, описание, жанры)
    search_url = f"https://api.kinopoisk.dev/v1.4/movie/search?page=1&limit=1&query={title}"
    headers = {"X-API-KEY": get_kinopoisk_key(), "Accept": "application/json"}
    try:
        res = http_client.get(search_url, headers=headers, proxies=proxies, timeout=10)
        res.raise_for_status()
        data = res.json()
        if data.get("docs"):
            item = data["docs"][0]
            rus_name = item.get("name") or item.get("alternativeName") or title
            eng_name = item.get("enName") or item.get("alternativeName") or ""
            year = str(item.get("year", "????"))
            genres = [g.get("name", "").capitalize() for g in item.get("genres", [])]
            poster_url = item.get("poster", {}).get("url", "")
            overview = item.get("description") or item.get("shortDescription") or "Описание отсутствует."
            tmdb_rating = item.get("rating", {}).get("kp", 0.0)
            
            trailers = item.get("videos", {}).get("trailers", [])
            for t in trailers:
                url = t.get("url", "")
                site = str(t.get("site", "")).lower()
                if "youtube" in site or "youtube.com" in url.lower() or "youtu.be" in url.lower():
                    trailer_url = url
                    break
            if not trailer_url and trailers:
                trailer_url = trailers[0].get("url", "")
    except Exception as e:
        logger.error(f"Ошибка Kinopoisk API: {e}")

    # 2. Поиск в TMDB только для получения оценки и трейлера
    if tmdb_key:
        try:
            tmdb_type = "tv" if media_type == "tv" else "movie"
            search_q = eng_name if eng_name else rus_name
            search_url = f"https://api.themoviedb.org/3/search/{tmdb_type}?api_key={tmdb_key}&query={search_q}&language=ru-RU"
            res = http_client.get(search_url, proxies=proxies, timeout=10)
            res.raise_for_status()
            data = res.json()
            
            if data.get("results"):
                item = data["results"][0]
                media_id = item.get("id")
                
                det_url = f"https://api.themoviedb.org/3/{tmdb_type}/{media_id}?api_key={tmdb_key}&language=ru-RU&append_to_response=videos"
                det_res = http_client.get(det_url, proxies=proxies, timeout=10).json()
                
                tmdb_rating = round(det_res.get("vote_average", tmdb_rating), 1)
                
                tmdb_trailer_url = ""
                vids = det_res.get("videos", {}).get("results", [])
                for v in vids:
                    if v.get("site") == "YouTube":
                        tmdb_trailer_url = f"https://www.youtube.com/watch?v={v.get('key')}"
                        break
                        
                if not tmdb_trailer_url:
                    en_vid_url = f"https://api.themoviedb.org/3/{tmdb_type}/{media_id}/videos?api_key={tmdb_key}"
                    en_vids = http_client.get(en_vid_url, proxies=proxies, timeout=5).json().get("results", [])
                    for v in en_vids:
                        if v.get("site") == "YouTube":
                            tmdb_trailer_url = f"https://www.youtube.com/watch?v={v.get('key')}"
                            break
                            
                if tmdb_trailer_url:
                    trailer_url = tmdb_trailer_url
        except Exception as e:
            logger.error(f"Ошибка TMDB API: {e}")

    # Блок трейлера
    if trailer_url and ("youtube.com" in trailer_url or "youtu.be" in trailer_url):
        embed_url = trailer_url.replace("watch?v=", "embed/")
        trailer_block = f'<iframe width="560" height="315" src="{embed_url}" title="YouTube video player" frameborder="0" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe>'
    elif trailer_url:
        trailer_block = f"[Смотреть трейлер]({trailer_url})"
    else:
        yt_query = f"{rus_name} {year} трейлер на русском".replace(" ", "+")
        trailer_block = f"[Искать трейлер на YouTube](https://www.youtube.com/results?search_query={yt_query})"

    # Формируем заголовок файла
    if eng_name and eng_name.lower() != rus_name.lower():
        full_title = f"{eng_name} ({rus_name})"
    else:
        full_title = rus_name

    safe_title = "".join(c for c in full_title if c not in r'<>:"/\|?*').strip()
    filename = f"{safe_title}.md"

    # Создаём директорию
    movies_dir = os.path.join(get_vault_path(), "Movies")
    os.makedirs(movies_dir, exist_ok=True)
    filepath = os.path.join(movies_dir, filename)

    if os.path.exists(filepath):
        # Если фильм уже есть, обновляем только его статус и дату
        import re
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        
        content = re.sub(r'^status:\s*".*?"', f'status: "{status}"', content, flags=re.MULTILINE)
        content = re.sub(r'^date_watched:\s*".*?"', f'date_watched: "{time.strftime("%Y-%m-%d")}"', content, flags=re.MULTILINE)
        
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
        
        logger.info(f"Статус медиа обновлён: {filename}")
        return True, filename

    # Формируем YAML жанры
    genres_yaml = "\n  - ".join([""] + [f'"{g}"' for g in genres if g])

    md_content = f"""---
type: {media_type}
title: "{rus_name}"
original_title: "{eng_name}"
year: {year}
rating: {user_rating}
tmdb_rating: {tmdb_rating}
status: "{status}"
date_watched: "{time.strftime('%Y-%m-%d')}"
genres:{genres_yaml}
---
![Постер]({poster_url})

## 📖 Описание
{overview}

## 🎬 Трейлер
{trailer_block}

## ✍️ Мой отзыв
{user_review}
"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md_content)

    logger.info(f"Медиа создано: {filename}")
    return True, filename
