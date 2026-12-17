#!/usr/bin/env python3
"""Консольная оболочка управления локальным Qwen и Telegram-ботом."""

import asyncio
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import config
import db
from telegram import Bot


BOT_DIR = Path(__file__).resolve().parent
LOCAL_ENV = config.load_env()

QWEN_DIR = Path(
    LOCAL_ENV.get("QWEN_DIR", str(BOT_DIR / "qwen-stack"))
).expanduser()
QWEN_SCRIPT = BOT_DIR / "run-qwen.sh"
QWEN_ENV = {**os.environ, **LOCAL_ENV}

BOT_SCRIPT = BOT_DIR / "bot.py"
PYTHON = BOT_DIR / "venv" / "bin" / "python"

DATA_DIR = BOT_DIR / "data"
QUEUE_STATUS = DATA_DIR / "queue-status.json"

LOG_DIR = Path(
    LOCAL_ENV.get("QWEN_LOG_DIR", str(QWEN_DIR / "logs"))
).expanduser()
BOT_LOG = Path(config.get_config()["logging"]["file"]).expanduser()
LLAMA_LOG = LOG_DIR / "llama-server-qwen.log"
WEB_LOG = LOG_DIR / "websearch.log"

LLM_URL = config.get_config()["llm"]["base_url"]
HEALTH_URL = LLM_URL + "/health"

START_TIMEOUT = 120
POLL_INTERVAL = 1

START_MESSAGE = """🌸✨ Ваша няшка снова в сети! ✨🌸

💜 Квен проснулся, сервер прогрелся, а я уже готова к общению!
🤖 Модель и Websearch MCP работают.

Хорошего вам общения! 🐾"""

STOP_MESSAGE = """🌙💤 Няшка отправляется отдыхать...

💜 Спасибо за общение!
🖥️ Сервер тоже устал и уходит на заслуженный отдых.

Удачи вам, до новых встреч! 🐾✨"""


def process_exists(fragment):
    """Ищет процесс по фрагменту командной строки."""
    proc_dir = Path("/proc")

    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue

        try:
            cmdline = (entry / "cmdline").read_bytes()
            if fragment.encode() in cmdline:
                return True
        except (OSError, PermissionError):
            continue

    return False


def http_ready(url):
    try:
        with urlopen(url, timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def port_ready(host, port):
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def read_queue_status():
    try:
        data = json.loads(QUEUE_STATUS.read_text(encoding="utf-8"))
        return data
    except (OSError, json.JSONDecodeError):
        return None


class Launcher:
    def __init__(self):
        self.qwen_proc = None
        self.bot_proc = None

        self.owns_qwen = False
        self.owns_bot = False

        self.running = True
        self.started_successfully = False
        self.notify_on_stop = True

    def qwen_running(self):
        return (
            self.qwen_proc is not None
            and self.qwen_proc.poll() is None
        ) or process_exists(str(QWEN_SCRIPT))

    def bot_running(self):
        return (
            self.bot_proc is not None
            and self.bot_proc.poll() is None
        ) or process_exists(str(BOT_SCRIPT))

    def start_qwen(self):
        print("[1/2] Запуск модели и Websearch MCP...")

        model_ready = http_ready(HEALTH_URL)
        mcp_ready = port_ready("127.0.0.1", 8642)

        if model_ready and mcp_ready:
            print("      ✓ Модель доступна")
            print("      ✓ Websearch MCP доступен")
            return True

        if model_ready and not mcp_ready:
            print("[ERROR] Модель работает, но MCP недоступен.")
            print("Не запускаю второй экземпляр Qwen.")
            return False

        if self.qwen_running():
            print("      Ожидаю готовности уже запущенного Qwen...")
        else:
            if not QWEN_SCRIPT.is_file():
                print(f"[ERROR] Не найден {QWEN_SCRIPT}")
                return False

            self.qwen_proc = subprocess.Popen(
                ["bash", str(QWEN_SCRIPT)],
                cwd=BOT_DIR,
                env=QWEN_ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.owns_qwen = True

        deadline = time.monotonic() + START_TIMEOUT

        while time.monotonic() < deadline:
            model_ready = http_ready(HEALTH_URL)
            mcp_ready = port_ready("127.0.0.1", 8642)

            if model_ready and mcp_ready:
                print("      ✓ Модель доступна")
                print("      ✓ Websearch MCP доступен")
                return True

            if self.qwen_proc and self.qwen_proc.poll() is not None:
                print("[ERROR] run-qwen.sh завершился.")
                print(f"Проверь: {LLAMA_LOG}")
                print(f"Проверь: {WEB_LOG}")
                return False

            time.sleep(POLL_INTERVAL)

        print("[ERROR] Истекло время ожидания запуска модели/MCP.")
        print(f"Модель: {'OK' if model_ready else 'недоступна'}")
        print(f"MCP: {'OK' if mcp_ready else 'недоступен'}")
        return False

    def start_bot(self):
        if self.bot_running():
            print("[OK] Telegram-бот уже запущен.")
            return True

        if not PYTHON.is_file():
            print(f"[ERROR] Не найден Python: {PYTHON}")
            return False

        if not BOT_SCRIPT.is_file():
            print(f"[ERROR] Не найден {BOT_SCRIPT}")
            return False

        print("[START] Запускаю Telegram-бота...")

        self.bot_proc = subprocess.Popen(
            [str(PYTHON), str(BOT_SCRIPT)],
            cwd=BOT_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        self.owns_bot = True
        time.sleep(2)

        if self.bot_proc.poll() is not None:
            print("[ERROR] Telegram-бот завершился при запуске.")
            print(f"Проверь лог: {BOT_LOG}")
            return False

        print("[OK] Telegram-бот запущен.")
        return True

    def broadcast_lifecycle(self, message):
        """Рассылает служебное сообщение во все известные чаты."""
        try:
            with db.get_db_connection() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT chat_id FROM dialogs ORDER BY chat_id"
                ).fetchall()

            chat_ids = [row["chat_id"] for row in rows]

            if not chat_ids:
                print("[WARN] Нет известных чатов для уведомления.")
                return

            print(f"[INFO] Рассылка уведомления в {len(chat_ids)} чата(ов)...")
            asyncio.run(self._send_messages(chat_ids, message))

        except Exception as exc:
            print(f"[WARN] Ошибка автоматической рассылки: {exc}")

    def start(self):
        print("\n===== АВТОМАТИЧЕСКИЙ ЗАПУСК =====")

        if not self.start_qwen():
            print("\n[ERROR] Не удалось запустить модель.")
            return False

        print("\n[2/2] Запуск Telegram-бота...")

        if not self.start_bot():
            print("\n[ERROR] Не удалось запустить Telegram-бота.")
            return False

        print("\n✓ Успешно запущено!\n")
        self.broadcast_lifecycle(START_MESSAGE)
        self.started_successfully = True
        return True

    def status(self):
        print("\n===== СОСТОЯНИЕ СИСТЕМЫ =====")

        print(
            "llama-server:",
            "работает" if http_ready(HEALTH_URL) else "недоступен",
        )

        print(
            "websearch MCP:",
            "доступен" if port_ready("127.0.0.1", 8642)
            else "недоступен",
        )

        print(
            "Telegram-бот:",
            "работает" if self.bot_running() else "не запущен",
        )

        print(
            "run-qwen.sh:",
            "работает" if self.qwen_running() else "не запущен",
        )

        print("Управление Qwen из launcher:", "да" if self.owns_qwen else "нет")
        print("Управление ботом из launcher:", "да" if self.owns_bot else "нет")

    def queue(self):
        data = read_queue_status()

        if data is None:
            print(
                "[INFO] Статус очереди пока не подключён. "
                "Нужно добавить запись queue-status.json в bot.py."
            )
            return

        print("\n===== FIFO QUEUE =====")
        print("Активный запрос:", data.get("current_chat_id") or "нет")
        print("Ожидает:", data.get("queue_size", 0))

        for index, chat_id in enumerate(
            data.get("queued_chat_ids", []), 1
        ):
            print(f"  {index}. chat_id={chat_id}")

        print("Обновлено:", data.get("updated_at", "неизвестно"))

    async def _send_one(self, bot, chat_id, text):
        try:
            await bot.send_message(chat_id=chat_id, text=text)
            print(f"[OK] Отправлено: {chat_id}")
            return True
        except Exception as exc:
            print(f"[ERROR] {chat_id}: {exc}")
            return False

    async def _send_messages(self, chat_ids, text):
        token = config.get_telegram_config()["bot_token"]

        if not token:
            print("[ERROR] TELEGRAM_BOT_TOKEN не задан.")
            return

        bot = Bot(token=token)

        try:
            await bot.initialize()

            success = 0

            for chat_id in chat_ids:
                if await self._send_one(bot, chat_id, text):
                    success += 1

            print(f"\nРезультат: {success}/{len(chat_ids)} успешно.")

        finally:
            await bot.shutdown()

    def send(self, argument):
        argument = argument.strip()

        if not argument:
            print("Использование: send <текст>")
            print("Или: send <chat_id> <текст>")
            return

        match = re.match(r"^(-?\d+)\s+(.+)$", argument, re.S)

        if match:
            chat_id = int(match.group(1))
            message = match.group(2).strip()

            if not message:
                print("[ERROR] Пустое сообщение.")
                return

            print(f"Отправка в чат {chat_id}...")
            asyncio.run(self._send_messages([chat_id], message))
            return

        message = argument

        with db.get_db_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT chat_id FROM dialogs ORDER BY chat_id"
            ).fetchall()

        chat_ids = [row["chat_id"] for row in rows]

        if not chat_ids:
            print("[ERROR] В базе нет известных чатов.")
            return

        print(f"\nБудет отправлено сообщение в {len(chat_ids)} чата(ов):")

        for index, chat_id in enumerate(chat_ids, 1):
            print(f"  {index}. {chat_id}")

        answer = input("\nПодтвердить рассылку? [y/N]: ").strip().lower()

        if answer not in ("y", "yes", "д", "да"):
            print("[CANCEL] Рассылка отменена.")
            return

        asyncio.run(self._send_messages(chat_ids, message))

    def logs(self):
        files = [BOT_LOG, LLAMA_LOG, WEB_LOG]
        existing = [str(path) for path in files if path.is_file()]

        if not existing:
            print("[ERROR] Файлы логов не найдены.")
            return

        print("Логи в реальном времени. Для выхода нажми Ctrl+C.\n")

        try:
            subprocess.run(
                ["tail", "-n", "30", "-f", *existing],
                check=False,
            )
        except KeyboardInterrupt:
            pass

        print("\nВозврат в launcher.")

    def help(self, topic=""):
        if topic == "send":
            print("""
send <текст>
    Рассылка сообщения по всем известным чатам.
    Перед отправкой требуется подтверждение y/n.

send <chat_id> <текст>
    Отправка сообщения в конкретный Telegram-чат.
    Подтверждение не требуется.
""")
            return

        print("""
===== QWEN LAUNCHER =====

start
    Запустить Qwen, websearch MCP и Telegram-бота.

status
    Показать состояние компонентов системы.

queue
    Показать активный запрос и ожидающие запросы FIFO.

send <текст>
    Разослать сообщение во все известные чаты.
    Перед отправкой будет запрос y/n.

send <chat_id> <текст>
    Отправить сообщение в конкретный чат.

logs
    Смотреть логи бота, llama-server и websearch MCP.
    Ctrl+C возвращает в консоль launcher.

tgreload
    Перезапустить только Telegram-бота. Qwen и Websearch MCP не затрагиваются.

escape
    Тихо завершить компоненты, запущенные launcher, без уведомления в Telegram.

help
    Показать эту справку.

help send
    Подробности команды send.

exit / quit
    Корректно остановить компоненты, запущенные launcher,
    отправить уведомление в Telegram и завершить работу.
""")

    def _find_bot_pids(self):
        """Находит процессы именно этого bot.py."""
        result = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                argv = [
                    item.decode(errors="replace")
                    for item in (entry / "cmdline").read_bytes().split(b"\\0")
                    if item
                ]
                if str(BOT_SCRIPT) in argv:
                    result.append(int(entry.name))
                    continue
                if BOT_SCRIPT.name in argv:
                    if (entry / "cwd").resolve() == BOT_DIR:
                        result.append(int(entry.name))
            except OSError:
                continue
        return sorted(set(result))

    @staticmethod
    def _bot_pid_alive(pid):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            return stat[stat.rfind(")") + 2] != "Z"
        except (OSError, IndexError):
            return False

    def _stop_bot_processes(self):
        pids = self._find_bot_pids()
        if not pids:
            print("[INFO] Процесс Telegram-бота не найден.")
            self.bot_proc = None
            self.owns_bot = False
            return

        def signal_all(sig):
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass

        def wait_all(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if not any(self._bot_pid_alive(pid) for pid in pids):
                    return True
                time.sleep(0.2)
            return not any(self._bot_pid_alive(pid) for pid in pids)

        print("[STOP] Останавливаю Telegram-бота...")
        signal_all(signal.SIGINT)
        if not wait_all(15):
            print("[WARN] Бот не завершился. Отправляю SIGTERM.")
            signal_all(signal.SIGTERM)
        if not wait_all(5):
            print("[WARN] Бот не завершился. Отправляю SIGKILL.")
            signal_all(signal.SIGKILL)
            wait_all(2)

        if self.bot_proc is not None:
            try:
                self.bot_proc.wait(timeout=1)
            except (subprocess.TimeoutExpired, ChildProcessError):
                pass

        self.bot_proc = None
        self.owns_bot = False

    def tgreload(self):
        """Перезапускает Telegram-бота, не трогая Qwen и MCP."""
        print("\n===== ПЕРЕЗАПУСК TELEGRAM-БОТА =====")
        self._stop_bot_processes()
        time.sleep(0.5)
        if self.start_bot():
            print("[OK] Telegram-бот перезапущен. Qwen и Websearch MCP продолжают работать.")
        else:
            print("[ERROR] Не удалось запустить Telegram-бота.")

    def stop(self, notify=True):
        print("\n===== ЗАВЕРШЕНИЕ =====")

        if notify and self.started_successfully:
            self.broadcast_lifecycle(STOP_MESSAGE)
            self.started_successfully = False

        if self.owns_bot and self.bot_proc:
            if self.bot_proc.poll() is None:
                print("[STOP] Останавливаю Telegram-бота...")
                self.bot_proc.send_signal(signal.SIGINT)

                try:
                    self.bot_proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    print("[WARN] Бот не завершился. Отправляю SIGTERM.")
                    self.bot_proc.terminate()
                    try:
                        self.bot_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.bot_proc.kill()

        if self.owns_qwen and self.qwen_proc:
            if self.qwen_proc.poll() is None:
                print("[STOP] Останавливаю run-qwen.sh...")
                self.qwen_proc.send_signal(signal.SIGINT)

                try:
                    self.qwen_proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    print("[WARN] Скрипт не завершился. Отправляю SIGTERM.")
                    self.qwen_proc.send_signal(signal.SIGTERM)

                    try:
                        self.qwen_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        print("[WARN] Принудительно завершаю группу Qwen.")
                        try:
                            os.killpg(self.qwen_proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        self.qwen_proc.wait()

        print("[OK] Завершение launcher.")

    def execute(self, command):
        command = command.strip()

        if not command:
            return

        name, _, argument = command.partition(" ")
        name = name.lower()
        argument = argument.strip()

        if name == "start":
            self.start()
        elif name == "status":
            self.status()
        elif name == "queue":
            self.queue()
        elif name == "send":
            self.send(argument)
        elif name == "logs":
            self.logs()
        elif name == "tgreload":
            self.tgreload()
        elif name == "help":
            self.help(argument.lower())
        elif name == "escape":
            self.notify_on_stop = False
            self.running = False
        elif name in ("exit", "quit"):
            self.notify_on_stop = True
            self.running = False
        else:
            print(f"Неизвестная команда: {name}. Введи help.")

    def run(self):
        print("Qwen Launcher")
        print("Автоматический запуск компонентов...")

        if not self.start():
            print("\nЗапуск не завершён. Консоль управления не открыта.")
            self.stop()
            return

        print("Введи help для списка команд.\n")

        while self.running:
            try:
                command = input("qwen> ")
                self.execute(command)
            except KeyboardInterrupt:
                print("\nИспользуй exit для завершения.")
            except EOFError:
                self.running = False
            except Exception as exc:
                print(f"[ERROR] {type(exc).__name__}: {exc}")

        self.stop(notify=self.notify_on_stop)



def main():
    if not PYTHON.is_file():
        raise SystemExit(f"Не найден venv Python: {PYTHON}")

    cfg = config.check_config()

    if not cfg["valid"]:
        raise SystemExit("; ".join(cfg["issues"]))

    if not QWEN_SCRIPT.is_file():
        raise SystemExit(f"Не найден скрипт: {QWEN_SCRIPT}")

    launcher = Launcher()
    launcher.run()


if __name__ == "__main__":
    main()
