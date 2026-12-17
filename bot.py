"""Telegram-бот Квен."""
import asyncio
import logging
from pathlib import Path
import json

from telegram import Update, MessageEntity
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ContextTypes, filters,
)

import config
import db
import llm
from formatting import format_markdown

BOT_DIR = Path(__file__).resolve().parent
ACCESS_PATH = BOT_DIR / "access.json"
PERSONALITY_PATH = BOT_DIR / "personality.md"


def setup_logging():
    cfg = config.get_config()["logging"]
    log_path = Path(cfg["file"]).expanduser()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        filename=str(log_path),
        level=getattr(logging, cfg["level"], logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


logger = logging.getLogger("qwen-bot")


class QwenBot:
    def __init__(self):
        cfg = config.get_config()

        self.llm_config = cfg["llm"]
        self.llm_client = llm.LLMClient(**self.llm_config)
        self.access_config = self._load_access_config()
        self.personality = self._load_personality()
        # Единая FIFO-очередь запросов ко всей модели.
        self.request_queue = asyncio.Queue()
        self.worker_task = None
        self.worker_active = False

    def _load_access_config(self):
        default = {
            "private_user_ids": [],
            "group_chat_ids": [],
            "group_user_ids": [],
        }

        try:
            if ACCESS_PATH.exists():
                loaded = json.loads(
                    ACCESS_PATH.read_text(encoding="utf-8")
                )
                return {**default, **loaded}

        except (OSError, json.JSONDecodeError) as exc:
            logger.error("Ошибка access.json: %s", exc)

        return default

    def _load_personality(self):
        try:
            return PERSONALITY_PATH.read_text(encoding="utf-8")
        except OSError:
            return "Ты — Квен, дружелюбный технический ассистент. Отвечай на русском."

    def check_access(self, user_id, chat_id, chat_type):
        cfg = self.access_config

        if chat_type == ChatType.PRIVATE:
            return (
                user_id is not None
                and user_id in cfg["private_user_ids"]
            )

        if chat_type in (ChatType.GROUP, ChatType.SUPERGROUP):
            return (
                chat_id in cfg["group_chat_ids"]
                or (
                    user_id is not None
                    and user_id in cfg["group_user_ids"]
                )
            )

        return False

    def addressed_in_group(self, message, context):
        bot_id = context.bot.id

        reply = message.reply_to_message

        if reply and reply.from_user and reply.from_user.id == bot_id:
            return True

        username = context.bot.username

        for entity in message.entities or []:
            if entity.type == MessageEntity.TEXT_MENTION:
                if entity.user and entity.user.id == bot_id:
                    return True

            elif entity.type == MessageEntity.MENTION and username:
                mention = message.text[
                    entity.offset:entity.offset + entity.length
                ]

                if mention.casefold() == f"@{username}".casefold():
                    return True

        return False

    async def send_text(self, update, text):
        if not update.effective_message:
            return

        chunks = format_markdown(text)

        for chunk in chunks:
            await update.effective_message.reply_text(
                chunk,
                parse_mode="HTML",
            )

    async def start(self, update, context):
        user = update.effective_user
        chat = update.effective_chat

        if not user or not chat:
            return

        await self.send_text(
            update,
            f"Привет! Я Квен — локальный ассистент на базе "
            f"{self.llm_config['model']}.\n"
            f"Твой Telegram ID: {user.id}\n"
            "Для личного доступа добавь ID в private_user_ids файла access.json.",
        )

    async def help(self, update, context):
        await self.send_text(
            update,
            "Команды:\n"
            "/start — приветствие и ID\n"
            "/id — показать ID\n"
            "/help — справка\n"
            "/reset — очистить историю\n"
            "/version — версия модели",
        )

    async def show_id(self, update, context):
        user = update.effective_user
        chat = update.effective_chat

        if user and chat:
            await self.send_text(
                update,
                f"Твой user ID: {user.id}\nChat ID: {chat.id}",
            )

    async def reset(self, update, context):
        chat = update.effective_chat
        user = update.effective_user

        if (
            not chat or not user
            or not self.check_access(user.id, chat.id, chat.type)
        ):
            await self.send_text(update, "Доступ запрещён.")
            return

        db.reset_chat_history(chat.id)
        await self.send_text(update, "История этого чата очищена.")

    async def version(self, update, context):
        await self.send_text(
            update,
            f"Квен v1.2\n"
            f"Модель: {self.llm_config['model']}\n"
            f"Контекст: {self.llm_config['context_size']}\n"
            "Лимит ответа со стороны бота: отключён",
        )

    async def edit_progress(self, progress_message, parts, stats=None):
        current = "".join(parts).strip()

        if current:
            text = (
                "Промежуточный ответ:\n\n"
                + current[-3000:]
                + "\n\nОтвет ещё формируется…"
            )
        else:
            text = "Квен обрабатывает запрос и формирует ответ…"

        if stats is not None:
            text += "\n\n" + self.format_generation_stats(stats)

        try:
            await progress_message.edit_text(text, parse_mode=None)
        except Exception:
            logger.exception("Ошибка обновления прогресса")

    async def handle_message(self, update, context):
        user = update.effective_user
        chat = update.effective_chat
        message = update.effective_message

        if not user or not chat or not message or not message.text:
            return

        is_group = chat.type in (
            ChatType.GROUP,
            ChatType.SUPERGROUP,
        )

        if is_group and not self.addressed_in_group(message, context):
            return

        if not self.check_access(user.id, chat.id, chat.type):
            await self.send_text(
                update,
                "Доступ запрещён. Проверь access.json.",
            )
            return

        position = (
            self.request_queue.qsize()
            + (1 if self.worker_active else 0)
            + 1
        )

        if position == 1 and not self.worker_active:
            status = "Запрос принят. Начинаю обработку…"
        else:
            status = (
                f"Запрос принят. Место в очереди: {position}. "
                "Дождись своей очереди."
            )

        try:
            progress_message = await message.reply_text(status)
        except Exception:
            logger.exception("Не удалось отправить статус очереди")
            return

        request = {
            "update": update,
            "message": message,
            "user": user,
            "chat": chat,
            "progress_message": progress_message,
        }

        self.request_queue.put_nowait(request)

        if self.worker_task is None or self.worker_task.done():
            self.worker_task = asyncio.create_task(
                self.queue_worker(),
                name="qwen-request-queue",
            )

        logger.info(
            "Запрос добавлен в очередь: chat_id=%s, position=%s",
            chat.id,
            position,
        )

    async def queue_worker(self):
        logger.info("Worker очереди запущен")

        while True:
            request = await self.request_queue.get()
            self.worker_active = True

            try:
                await self.process_request(request)
            except Exception:
                logger.exception("Необработанная ошибка worker")
            finally:
                self.worker_active = False
                self.request_queue.task_done()

    async def monitor_generation(self, stats):
        """Собирает статистику генерации из llama.cpp /slots."""
        stats["_task_id"] = None
        stats["_last_decoded"] = 0
        stats["_last_update"] = None

        loop = asyncio.get_running_loop()

        while True:
            await asyncio.sleep(1)
            now = loop.time()

            sample = await self.llm_client.get_generation_stats()

            if not sample or not sample["is_processing"]:
                continue

            task_id = sample["id_task"]
            decoded = sample["n_decoded"]

            if task_id != stats["_task_id"]:
                stats["_task_id"] = task_id
                stats["_last_decoded"] = decoded
                stats["_last_update"] = now
                stats["last_speed"] = 0.0
                continue

            previous = stats["_last_decoded"]
            previous_time = stats["_last_update"]

            delta = max(0, decoded - previous)
            elapsed = now - previous_time if previous_time is not None else 0

            stats["_last_decoded"] = decoded
            stats["_last_update"] = now

            if delta > 0 and elapsed > 0:
                stats["tokens"] += delta
                stats["active_time"] += elapsed
                stats["last_speed"] = delta / elapsed
            elif elapsed > 0:
                stats["last_speed"] = 0.0

    async def finalize_generation_stats(self, stats):
        """Учитывает последний прирост токенов после завершения генерации."""
        try:
            sample = await self.llm_client.get_generation_stats()

            if not sample:
                return

            if sample["id_task"] != stats.get("_task_id"):
                return

            decoded = sample["n_decoded"]
            previous = stats.get("_last_decoded", 0)
            delta = max(0, decoded - previous)

            if delta <= 0:
                return

            loop = asyncio.get_running_loop()
            previous_time = stats.get("_last_update")
            elapsed = (
                min(loop.time() - previous_time, 2.0)
                if previous_time is not None
                else 0.0
            )

            stats["tokens"] += delta
            stats["active_time"] += max(0.0, elapsed)

            if elapsed > 0:
                stats["last_speed"] = delta / elapsed

            stats["_last_decoded"] = decoded

        except Exception:
            logger.debug("Не удалось получить финальную статистику", exc_info=True)

    def format_generation_stats(self, stats):
        """Форматирует текущую статистику генерации."""
        tokens = stats["tokens"]
        active_time = stats["active_time"]
        average = tokens / active_time if active_time > 0 else 0

        minutes, seconds = divmod(int(active_time), 60)

        return (
            f"🔤 Токенов: {tokens:,}\n"
            f"⚡ Сейчас: {stats['last_speed']:.1f} ток/с\n"
            f"📊 Средняя: {average:.1f} ток/с\n"
            f"⏱️ Генерация: {minutes:02d}:{seconds:02d}"
        ).replace(",", " ")

    async def process_request(self, request):
        update = request["update"]
        message = request["message"]
        user = request["user"]
        chat = request["chat"]
        progress_message = request["progress_message"]

        generation_task = None
        monitor_task = None
        parts = []

        stats = {
            "tokens": 0,
            "active_time": 0.0,
            "last_speed": 0.0,
        }

        try:
            await progress_message.edit_text("Думаю…")

            db.add_message(
                chat.id,
                "user",
                message.text,
                user_id=user.id,
                username=user.username,
                first_name=user.first_name,
                is_private=(chat.type == ChatType.PRIVATE),
            )

            history = db.get_chat_history(chat.id, limit=20)
            memories = db.get_user_memories(user.id, limit=8)

            system_prompt = self.personality.strip()

            if memories:
                memory_text = "\n".join(
                    f"- {item['content']} "
                    f"(важность {item['importance']}/10)"
                    for item in memories
                )

                system_prompt += (
                    "\n\nПроверенные сведения о собеседнике:\n"
                    + memory_text
                )

            messages = [
                {"role": "system", "content": system_prompt}
            ]

            for item in history:
                if item["role"] not in {"user", "assistant"}:
                    continue

                content = item["content"]

                if item["role"] == "user" and chat.type in (
                    ChatType.GROUP, ChatType.SUPERGROUP
                ):
                    author = item.get("first_name") or "Участник"
                    username = item.get("username")
                    user_id = item.get("user_id")

                    if username:
                        author += f" (@{username})"
                    if user_id is not None:
                        author += f", Telegram ID: {user_id}"

                    content = f"[Сообщение от {author}]:\n{content}"

                messages.append({
                    "role": item["role"],
                    "content": content,
                })

            async def collect():
                async for piece in self.llm_client.chat_stream(messages):
                    parts.append(piece)

            generation_task = asyncio.create_task(collect())
            monitor_task = asyncio.create_task(
                self.monitor_generation(stats),
                name="qwen-generation-stats",
            )

            while not generation_task.done():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(generation_task),
                        timeout=20,
                    )
                except asyncio.TimeoutError:
                    await self.edit_progress(
                        progress_message,
                        parts,
                        stats,
                    )

            await generation_task

            response = "".join(parts).strip()

            if not response:
                response = (
                    "Модель вернула пустой ответ. Попробуй ещё раз."
                )

            db.add_message(
                chat.id,
                "assistant",
                response,
                is_private=(chat.type == ChatType.PRIVATE),
            )

            try:
                await progress_message.delete()
            except Exception:
                logger.exception("Не удалось удалить статус")

            await self.send_text(update, response)

        except asyncio.CancelledError:
            logger.info(
                "Запрос отменён при завершении: chat_id=%s",
                chat.id,
            )

            if generation_task and not generation_task.done():
                generation_task.cancel()
                try:
                    await generation_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("Ошибка отмены генерации")

            try:
                await progress_message.edit_text(
                    "Запрос отменён: бот завершает работу."
                )
            except Exception:
                pass

            raise

        except Exception:
            logger.exception(
                "Ошибка обработки запроса: chat_id=%s",
                chat.id,
            )

            if generation_task and not generation_task.done():
                generation_task.cancel()

                try:
                    await generation_task
                except asyncio.CancelledError:
                    pass

            try:
                await progress_message.delete()
            except Exception:
                pass

            await self.send_text(
                update,
                "Не удалось получить ответ от локальной модели. "
                "Проверь llama-server и журнал бота.",
            )

        finally:
            if monitor_task and not monitor_task.done():
                monitor_task.cancel()
                try:
                    await monitor_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("Ошибка остановки монитора статистики")

            if generation_task and generation_task.done() and not generation_task.cancelled():
                await self.finalize_generation_stats(stats)

    async def post_stop(self, application):
        # Останавливаем worker до закрытия Telegram API.
        if self.worker_task and not self.worker_task.done():
            self.worker_task.cancel()

            try:
                await self.worker_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Ошибка завершения worker")

        # Уведомляем пользователей об отменённых запросах.
        while not self.request_queue.empty():
            try:
                request = self.request_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

            try:
                await request["progress_message"].edit_text(
                    "Запрос отменён: бот завершает работу."
                )
            except Exception:
                logger.exception("Не удалось уведомить об отмене запроса")
            finally:
                self.request_queue.task_done()

        self.worker_active = False

    async def post_shutdown(self, application):
        await self.llm_client.close()


def main():
    setup_logging()

    cfg = config.check_config()

    if not cfg["valid"]:
        raise SystemExit("; ".join(cfg["issues"]))

    bot = QwenBot()

    application = (
        Application.builder()
        .token(cfg["config"]["telegram"]["bot_token"])
        .post_stop(bot.post_stop)
        .post_shutdown(bot.post_shutdown)
        .build()
    )

    application.add_handler(CommandHandler("start", bot.start))
    application.add_handler(CommandHandler("help", bot.help))
    application.add_handler(CommandHandler("id", bot.show_id))
    application.add_handler(CommandHandler("reset", bot.reset))
    application.add_handler(CommandHandler("version", bot.version))

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            bot.handle_message,
        )
    )

    logger.info("Квен запускается")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
