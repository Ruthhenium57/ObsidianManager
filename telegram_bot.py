"""
Обёртка для Telegram Bot API: отправка, редактирование, скачивание файлов.
Поддержка inline-кнопок и callback queries.
"""
import os
from utils import http_client
import logging
import time

from config import get_telegram_token, get_allowed_user_id, get_offset_file

logger = logging.getLogger(__name__)


class TelegramBot:
    """Работа с Telegram Bot API."""

    def __init__(self):
        self.token = get_telegram_token()
        self.allowed_user_id = get_allowed_user_id()
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    # ─── Offset (для getUpdates) ────────────────────────────

    def get_offset(self) -> int:
        path = get_offset_file()
        if os.path.exists(path):
            with open(path, "r") as f:
                return int(f.read().strip())
        return 0

    def save_offset(self, offset: int):
        with open(get_offset_file(), "w") as f:
            f.write(str(offset))

    # ─── Получение обновлений ───────────────────────────────

    def get_updates(self, timeout: int = 30) -> list[dict]:
        """
        Получает новые сообщения из Telegram (long polling).
        
        Args:
            timeout: Таймаут long polling в секундах (по умолчанию 30).
        """
        offset = self.get_offset()
        try:
            resp = http_client.get(
                f"{self.base_url}/getUpdates",
                params={
                    "offset": offset + 1,
                    "timeout": timeout,
                    "allowed_updates": '["message","callback_query"]'
                },
                timeout=timeout + 5  # HTTP timeout > long polling timeout
            )
            return resp.json().get("result", [])
        except Exception as e:
            logger.error(f"Ошибка получения обновлений: {e}")
            return []

    # ─── Отправка сообщений ─────────────────────────────────

    def send_message(self, chat_id: int, text: str, parse_mode: str = "Markdown",
                     reply_markup: dict | None = None) -> dict | None:
        """Отправляет сообщение в чат. Опционально с inline-кнопками."""
        try:
            payload = {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup

            resp = http_client.post(f"{self.base_url}/sendMessage", json=payload)
            data = resp.json()
            if data.get("ok"):
                return data["result"]
            else:
                logger.error(f"sendMessage error: {data}")
                return None
        except Exception as e:
            logger.error(f"sendMessage exception: {e}")
            return None

    def edit_message(self, chat_id: int, message_id: int, text: str,
                     parse_mode: str = "Markdown", reply_markup: dict | None = None):
        """Редактирует существующее сообщение."""
        try:
            payload = {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "parse_mode": parse_mode
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup

            http_client.post(f"{self.base_url}/editMessageText", json=payload)
        except Exception as e:
            logger.error(f"editMessageText error: {e}")

    def delete_message(self, chat_id: int, message_id: int):
        """Удаляет сообщение."""
        try:
            http_client.post(
                f"{self.base_url}/deleteMessage",
                json={
                    "chat_id": chat_id,
                    "message_id": message_id
                }
            )
        except Exception as e:
            logger.error(f"deleteMessage error: {e}")

    # ─── Inline-кнопки ──────────────────────────────────────

    def send_inline_keyboard(self, chat_id: int, text: str,
                             buttons: list[list[dict]],
                             parse_mode: str = "Markdown") -> dict | None:
        """
        Отправляет сообщение с inline-клавиатурой.
        
        Args:
            chat_id: ID чата
            text: Текст сообщения
            buttons: Матрица кнопок [[{"text": "...", "callback_data": "..."}]]
            parse_mode: Формат текста
            
        Returns:
            Результат отправки или None
        """
        reply_markup = {"inline_keyboard": buttons}
        return self.send_message(chat_id, text, parse_mode, reply_markup)

    def answer_callback_query(self, callback_query_id: str, text: str = "",
                              show_alert: bool = False):
        """Отвечает на callback query (подтверждение нажатия кнопки)."""
        try:
            http_client.post(
                f"{self.base_url}/answerCallbackQuery",
                json={
                    "callback_query_id": callback_query_id,
                    "text": text,
                    "show_alert": show_alert
                }
            )
        except Exception as e:
            logger.error(f"answerCallbackQuery error: {e}")

    # ─── Отправка фото ──────────────────────────────────────

    def send_photo(self, chat_id: int, photo_path: str, caption: str = "",
                   parse_mode: str = "Markdown") -> dict | None:
        """Отправляет фото из файла."""
        try:
            with open(photo_path, "rb") as f:
                resp = http_client.post(
                    f"{self.base_url}/sendPhoto",
                    data={"chat_id": chat_id, "caption": caption, "parse_mode": parse_mode},
                    files={"photo": f}
                )
            data = resp.json()
            if data.get("ok"):
                return data["result"]
            else:
                logger.error(f"sendPhoto error: {data}")
                return None
        except Exception as e:
            logger.error(f"sendPhoto exception: {e}")
            return None

    # ─── Скачивание файлов ──────────────────────────────────

    def download_file(self, file_id: str, save_path: str) -> bool:
        """Скачивает файл по file_id из Telegram."""
        try:
            # Получаем file_path
            resp = http_client.get(f"{self.base_url}/getFile", params={"file_id": file_id})
            data = resp.json()
            if not data.get("ok"):
                logger.error(f"getFile error: {data}")
                return False

            file_path = data["result"]["file_path"]
            download_url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"

            # Скачиваем
            file_resp = http_client.get(download_url, timeout=30)
            os.makedirs(os.path.dirname(save_path), exist_ok=True)
            with open(save_path, "wb") as f:
                f.write(file_resp.content)

            logger.info(f"Файл скачан: {save_path}")
            return True
        except Exception as e:
            logger.error(f"download_file error: {e}")
            return False

    # ─── Установка команд бота ──────────────────────────────

    def set_commands(self):
        """Регистрирует slash-команды в меню Telegram."""
        commands = [
            {"command": "menu",      "description": "🏠 Главное меню-дашборд"},
            {"command": "spend",     "description": "💸 Быстрая трата"},
            {"command": "search",    "description": "🔍 Поиск по заметкам"},
            {"command": "tasks",     "description": "📋 Незавершённые задачи"},
            {"command": "finance",   "description": "💰 Финансовая сводка"},
            {"command": "movies",    "description": "🎬 Последние фильмы"},
            {"command": "books",     "description": "📚 Трекер книг"},
            {"command": "habits",    "description": "🔥 Привычки этой недели"},
            {"command": "sync",      "description": "🔄 Синхронизировать с Git"},
            {"command": "reminders", "description": "⏰ Предстоящие напоминания"},
            {"command": "bookmarks", "description": "🔖 Закладки"},
            {"command": "digest",    "description": "📋 Дневной дайджест"},
            {"command": "stats",     "description": "📊 Аналитический дашборд"},
            {"command": "weekly",    "description": "📊 Еженедельный отчет"},
            {"command": "history",   "description": "📜 История действий"},
            {"command": "undo",      "description": "↩️ Отменить последнее"},
            {"command": "help",      "description": "❓ Список команд"},
        ]
        try:
            http_client.post(
                f"{self.base_url}/setMyCommands",
                json={"commands": commands}
            )
            logger.info("Команды бота зарегистрированы")
        except Exception as e:
            logger.error(f"setMyCommands error: {e}")


class TelegramFeedback:
    """Прогресс-бар: отправляет и обновляет одно сообщение."""

    def __init__(self, bot: TelegramBot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.msg_id = None

    def update(self, text: str):
        """Отправляет или обновляет сообщение прогресса."""
        try:
            if not self.msg_id:
                result = self.bot.send_message(self.chat_id, text)
                if result:
                    self.msg_id = result["message_id"]
            else:
                self.bot.edit_message(self.chat_id, self.msg_id, text)
        except Exception as e:
            logger.error(f"TelegramFeedback error: {e}")

    def delete(self):
        """Удаляет сообщение прогресса."""
        if self.msg_id:
            self.bot.delete_message(self.chat_id, self.msg_id)
            self.msg_id = None
