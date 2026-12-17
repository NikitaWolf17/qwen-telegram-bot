# Qwen Telegram Bot

**Telegram-бот с локальной языковой моделью на базе llama.cpp.**

**Telegram bot powered by a locally hosted language model through llama.cpp.**

---

## 🇷🇺 Русский

### О проекте

Qwen Telegram Bot — проект Telegram-бота, подключённого к локально запущенной большой языковой модели через API сервера llama.cpp.

Проект предназначен для организации общения с локальной LLM через Telegram. Он включает обработку сообщений, управление генерацией, хранение истории диалогов и интеграцию с дополнительными сервисами.

Проект разрабатывался Никитой при участии ChatGPT (OpenAI) и Qwen. ChatGPT помогал с проектированием, написанием, анализом и исправлением программного кода. Qwen использовался как участник работы над проектом и языковая модель, интегрируемая в систему.

### Возможности

- Интеграция с Telegram через `python-telegram-bot`.
- Подключение локальных языковых моделей через API llama.cpp.
- Асинхронная очередь обработки запросов.
- Последовательная обработка генераций.
- Хранение диалогов и памяти в SQLite.
- Форматирование сообщений с использованием Markdown.
- Возможность подключения веб-поиска через MCP.
- Отдельный лаунчер для управления ботом и сервисами модели.
- Настраиваемые параметры генерации.
- Логирование работы приложения.

### Требования

- Linux.
- Python 3.10 или новее.
- Telegram-бот и токен от [@BotFather](https://t.me/BotFather).
- Установленный и настроенный llama.cpp.
- Совместимая языковая модель.
- Дополнительно: сервер веб-поиска с поддержкой MCP.

Модель, llama.cpp и сторонние сервисы не входят в состав репозитория.

### Установка

Клонирование репозитория:

```bash
git clone https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
cd YOUR_REPOSITORY
```

Создание виртуального окружения:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Установка зависимостей:

```bash
pip install -r requirements.txt
```

Создание локальных конфигурационных файлов:

```bash
cp .env.example .env
cp access.example.json access.json
```

Отредактируйте `.env` и укажите токен Telegram-бота и необходимые параметры подключения к LLM.

### Настройка

#### Переменные окружения

| Переменная | Назначение | Значение по умолчанию |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Токен Telegram-бота | Обязательно |
| `LLM_BASE_URL` | Адрес API llama.cpp | `http://127.0.0.1:8080` |
| `LLM_MODEL` | Название модели для API | `qwen3.5-9b` |
| `CTX_SIZE` | Размер контекста | `32768` |
| `LLM_MAX_TOKENS` | Максимальное количество токенов ответа | `2048` |
| `LLM_TEMPERATURE` | Температура генерации | `0.7` |
| `LLM_TOP_P` | Параметр Top-p | `0.9` |
| `LOG_LEVEL` | Уровень логирования | `INFO` |

Полный список параметров и пример конфигурации находятся в `.env.example`.

#### Настройка доступа

Файл `access.example.json` служит шаблоном для локального `access.json`.

Он содержит три списка:

- `private_user_ids` — идентификаторы пользователей личных чатов.
- `group_chat_ids` — идентификаторы групповых чатов.
- `group_user_ids` — идентификаторы пользователей групп.

Заполните их в соответствии с логикой проверки доступа, реализованной в боте.

Не публикуйте собственный `access.json`: он может содержать персональные идентификаторы.

### Запуск

Сначала запустите llama.cpp server и убедитесь, что он доступен по адресу, указанному в `.env`.

Затем запустите Telegram-бота:

```bash
source .venv/bin/activate
python bot.py
```

В проекте также присутствуют `launcher.py` и `run-qwen.sh`, предназначенные для управления ботом и сервисами модели.

Для использования лаунчера необходимо предварительно настроить пути к модели, исполняемому файлу llama.cpp и серверу MCP. Конкретная конфигурация зависит от системы.

### Структура проекта

```text
qwen-bot/
├── bot.py                 # Telegram-бот
├── config.py              # Загрузка конфигурации
├── db.py                  # Работа с SQLite
├── formatting.py          # Форматирование сообщений
├── llm.py                 # Интеграция с API языковой модели
├── launcher.py            # Управление сервисами
├── run-qwen.sh            # Запуск модели и MCP
├── personality.md         # Инструкции личности ассистента
├── requirements.txt       # Python-зависимости
├── .env.example           # Шаблон переменных окружения
├── access.example.json    # Шаблон настроек доступа
└── README.md              # Документация
```

Файлы базы данных, журналы, виртуальное окружение и личные настройки создаются локально и не должны попадать в репозиторий.

### Безопасность

- Никогда не публикуйте `.env` и токены Telegram.
- Не добавляйте в репозиторий `access.json` с личными идентификаторами.
- Не публикуйте пользовательские базы данных и историю диалогов.
- Не добавляйте файлы моделей и приватные конфигурации сторонних сервисов.
- Проверяйте содержимое коммитов перед отправкой на GitHub.

### Лицензия

Проект распространяется на условиях GNU General Public License v3.0 (GPL-3.0).

Полный текст лицензии находится в файле `LICENSE`.

---

## 🇬🇧 English

### About

Qwen Telegram Bot is a Telegram bot connected to a locally hosted large language model through the llama.cpp server API.

The project provides an interface for interacting with a local LLM through Telegram. It includes message processing, generation management, conversation storage, and optional integration with additional services.

The project was developed by Nikita with the assistance of ChatGPT (OpenAI) and Qwen. ChatGPT contributed to software design, code writing, analysis, and debugging. Qwen was also used as part of the development process and as the language model integrated into the system.

### Features

- Telegram integration using `python-telegram-bot`.
- Local LLM connectivity through the llama.cpp API.
- Asynchronous request queue.
- Sequential generation processing.
- Conversation and memory storage using SQLite.
- Markdown message formatting.
- Optional web search integration through MCP.
- Separate launcher for managing the bot and model services.
- Configurable generation parameters.
- Application logging.

### Requirements

- Linux.
- Python 3.10 or newer.
- A Telegram bot and a token from [@BotFather](https://t.me/BotFather).
- An installed and configured llama.cpp server.
- A compatible language model.
- Optional: an MCP-compatible web search server.

The model, llama.cpp, and third-party services are not included in this repository.

### Installation

Clone the repository:

```bash
git clone https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
cd YOUR_REPOSITORY
```

Create a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Create local configuration files:

```bash
cp .env.example .env
cp access.example.json access.json
```

Edit `.env` and provide your Telegram bot token and the required LLM connection settings.

### Configuration

#### Environment variables

| Variable | Description | Default |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Telegram bot token | Required |
| `LLM_BASE_URL` | llama.cpp API address | `http://127.0.0.1:8080` |
| `LLM_MODEL` | Model identifier for the API | `qwen3.5-9b` |
| `CTX_SIZE` | Context size | `32768` |
| `LLM_MAX_TOKENS` | Maximum response tokens | `2048` |
| `LLM_TEMPERATURE` | Generation temperature | `0.7` |
| `LLM_TOP_P` | Top-p sampling parameter | `0.9` |
| `LOG_LEVEL` | Logging level | `INFO` |

See `.env.example` for the configuration template.

#### Access configuration

`access.example.json` is a template for the local `access.json` file.

It contains three lists:

- `private_user_ids` — user IDs for private chats.
- `group_chat_ids` — group chat IDs.
- `group_user_ids` — user IDs allowed in groups.

Configure these lists according to the access-control logic implemented in the bot.

Do not publish your personal `access.json` file.

### Running

First, start the llama.cpp server and make sure it is accessible at the address configured in `.env`.

Then start the Telegram bot:

```bash
source .venv/bin/activate
python bot.py
```

The project also includes `launcher.py` and `run-qwen.sh` for managing the bot and model services.

The launcher requires local configuration for the model path, llama.cpp executable, and MCP server. The exact setup depends on your environment.

### Project structure

```text
qwen-bot/
├── bot.py                 # Telegram bot
├── config.py              # Configuration loader
├── db.py                  # SQLite database operations
├── formatting.py          # Message formatting
├── llm.py                 # Language model API integration
├── launcher.py            # Service management
├── run-qwen.sh            # Model and MCP startup script
├── personality.md         # Assistant personality instructions
├── requirements.txt       # Python dependencies
├── .env.example           # Environment configuration template
├── access.example.json    # Access configuration template
└── README.md              # Documentation
```

Database files, logs, virtual environments, and personal configuration are created locally and should not be committed to the repository.

### Security

- Never publish `.env` files or Telegram tokens.
- Do not commit `access.json` containing personal identifiers.
- Do not publish user databases or conversation history.
- Do not include model files or private third-party service configurations.
- Review your commits before pushing them to GitHub.

### License

This project is distributed under the GNU General Public License v3.0 (GPL-3.0).

The complete license text is provided in the `LICENSE` file.
