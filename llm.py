"""Асинхронный клиент llama.cpp с ограниченным доступом Telegram к MCP."""
import asyncio
import json
import logging
from typing import Any, AsyncIterator

import aiohttp


logger = logging.getLogger("qwen-bot.llm")

MAX_TOOL_ROUNDS = 6
ALLOWED_TOOL_PREFIX = "websearch_"


class LLMClient:
    def __init__(
        self,
        base_url="http://127.0.0.1:8080",
        model="qwen3.5-9b",
        context_size=32768,
        max_tokens=None,
        temperature=0.7,
        top_p=0.9,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.context_size = context_size
        self.max_tokens = max_tokens if max_tokens and max_tokens > 0 else None
        self.temperature = temperature
        self.top_p = top_p
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(
                total=None,
                connect=15,
                sock_read=None,
            )
            connector = aiohttp.TCPConnector(force_close=True)
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def get_generation_stats(self):
        """Возвращает состояние активной генерации llama.cpp."""
        session = await self._get_session()

        try:
            async with session.get(
                f"{self.base_url}/slots",
                timeout=aiohttp.ClientTimeout(total=3),
            ) as response:
                if response.status != 200:
                    return None

                slots = await response.json(content_type=None)

            if not isinstance(slots, list):
                return None

            for slot in slots:
                if not isinstance(slot, dict):
                    continue

                token_data = (slot.get("next_token") or [{}])[0]

                return {
                    "is_processing": bool(slot.get("is_processing")),
                    "id_task": slot.get("id_task"),
                    "n_decoded": int(token_data.get("n_decoded") or 0),
                }

        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError):
            logger.debug("Не удалось получить статистику llama.cpp", exc_info=True)

        return None

    def _payload(self, messages, stream, tools=None):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "stream": stream,
        }

        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens

        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        return payload

    async def _get_allowed_tools(self):
        """Получает список MCP-инструментов, разрешённых Telegram."""
        session = await self._get_session()

        async with session.get(f"{self.base_url}/tools") as response:
            if response.status != 200:
                body = (await response.text())[:1000]
                raise RuntimeError(
                    f"Не удалось получить MCP tools: "
                    f"HTTP {response.status}: {body}"
                )

            data = await response.json(content_type=None)

        if not isinstance(data, list):
            raise RuntimeError("Некорректный ответ GET /tools: ожидался список")

        allowed = {}
        definitions = []

        for item in data:
            if not isinstance(item, dict):
                continue

            name = item.get("tool")
            definition = item.get("definition")

            # mcp_server в этой сборке равен null.
            # Имя инструмента содержит префикс MCP-сервера.
            if (
                item.get("type") != "mcp"
                or not isinstance(name, str)
                or not name.startswith(ALLOWED_TOOL_PREFIX)
                or not isinstance(definition, dict)
            ):
                continue

            function = definition.get("function", {})
            if function.get("name") != name:
                logger.warning("Пропущен инструмент с несовпадающим именем: %r", name)
                continue

            allowed[name] = item
            definitions.append(definition)

        if not allowed:
            raise RuntimeError(
                "Не найдено ни одного разрешённого инструмента websearch_"
            )

        logger.debug("Telegram MCP allowlist: %s", sorted(allowed))
        return allowed, definitions

    async def _execute_tool(self, name, arguments, allowed):
        """Вызывает только инструмент из проверенного allowlist."""
        if name not in allowed:
            raise RuntimeError(
                f"Запрещён вызов MCP-инструмента из Telegram: {name}"
            )

        if not isinstance(arguments, dict):
            raise RuntimeError(f"Аргументы инструмента {name} должны быть JSON-объектом")

        session = await self._get_session()

        async with session.post(
            f"{self.base_url}/tools",
            json={
                "tool": name,
                "params": arguments,
            },
            headers={"Content-Type": "application/json"},
        ) as response:
            body = await response.text()

            if response.status != 200:
                raise RuntimeError(
                    f"MCP {name}: HTTP {response.status}: {body[:2000]}"
                )

        try:
            result = json.loads(body)
        except json.JSONDecodeError:
            return body

        if isinstance(result, dict):
            plain_text = result.get("plain_text_response")
            if isinstance(plain_text, str):
                return plain_text

            if result.get("isError") is True:
                return json.dumps(result, ensure_ascii=False)

        return json.dumps(result, ensure_ascii=False)

    async def _stream_one_turn(self, messages, tools):
        """Собирает один ответ модели, включая возможные tool_calls."""
        session = await self._get_session()
        payload = self._payload(messages, True, tools)

        text_parts = []
        tool_calls = {}

        try:
            async with session.post(
                f"{self.base_url}/v1/chat/completions",
                json=payload,
                headers={"Content-Type": "application/json"},
            ) as response:

                if response.status != 200:
                    raise RuntimeError(
                        f"LLM HTTP {response.status}: "
                        f"{(await response.text())[:2000]}"
                    )

                async for raw_line in response.content:
                    line = raw_line.decode("utf-8", errors="replace").strip()

                    if not line.startswith("data:"):
                        continue

                    data = line[5:].strip()

                    if data == "[DONE]":
                        break

                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if event.get("error"):
                        raise RuntimeError(
                            f"Ошибка llama-server: {event['error']}"
                        )

                    choices = event.get("choices", [])
                    if not choices:
                        continue

                    delta = choices[0].get("delta", {})

                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        text_parts.append(content)

                    # В SSE аргументы function могут приходить частями.
                    for part in delta.get("tool_calls", []) or []:
                        index = part.get("index")
                        if index is None:
                            continue

                        call = tool_calls.setdefault(
                            index,
                            {
                                "id": "",
                                "type": "function",
                                "function": {
                                    "name": "",
                                    "arguments": "",
                                },
                            },
                        )

                        if part.get("id"):
                            call["id"] = part["id"]

                        if part.get("type"):
                            call["type"] = part["type"]

                        function = part.get("function", {})

                        if function.get("name"):
                            call["function"]["name"] += function["name"]

                        if function.get("arguments"):
                            call["function"]["arguments"] += function["arguments"]

        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise RuntimeError(
                f"Ошибка соединения с llama-server: {exc}"
            ) from exc

        ordered_calls = [
            tool_calls[index]
            for index in sorted(tool_calls)
        ]

        return "".join(text_parts), ordered_calls

    async def chat_stream(self, messages) -> AsyncIterator[str]:
        """
        Генерирует ответ с MCP.
        Текст одного хода буферизуется до проверки tool_calls:
        промежуточный текст не попадёт в Telegram до завершения хода.
        """
        allowed, definitions = await self._get_allowed_tools()

        # Не изменяем историю, переданную вызывающим кодом.
        working_messages = [dict(message) for message in messages]

        for round_number in range(MAX_TOOL_ROUNDS + 1):
            content, tool_calls = await self._stream_one_turn(
                working_messages,
                definitions,
            )

            if not tool_calls:
                if content:
                    yield content
                return

            if round_number >= MAX_TOOL_ROUNDS:
                logger.warning("Достигнут предел MCP-циклов: %s", MAX_TOOL_ROUNDS)
                if content:
                    yield content
                else:
                    yield "Не удалось завершить поиск: превышен предел вызовов инструментов."
                return

            # Передаём модели её исходный запрос на вызов инструментов.
            working_messages.append({
                "role": "assistant",
                "content": content or None,
                "tool_calls": tool_calls,
            })

            for call in tool_calls:
                call_id = call.get("id")
                function = call.get("function", {})
                name = function.get("name", "")
                raw_arguments = function.get("arguments", "{}")

                if not call_id:
                    raise RuntimeError(
                        f"Модель вернула вызов {name} без tool_call id"
                    )

                # Проверяем имя до разбора и до выполнения запроса.
                if name not in allowed:
                    raise RuntimeError(
                        f"Модель запросила запрещённый инструмент: {name}"
                    )

                try:
                    arguments = json.loads(raw_arguments or "{}")
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"Некорректные JSON-аргументы инструмента {name}: "
                        f"{raw_arguments[:500]}"
                    ) from exc

                if not isinstance(arguments, dict):
                    raise RuntimeError(
                        f"Аргументы инструмента {name} должны быть объектом"
                    )

                logger.info("Telegram вызывает MCP: %s", name)

                result = await self._execute_tool(
                    name,
                    arguments,
                    allowed,
                )

                working_messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": result,
                })

        yield "Не удалось завершить запрос."

    async def chat(self, messages, stream=False):
        result = []
        async for chunk in self.chat_stream(messages):
            result.append(chunk)
        return "".join(result)

    async def test_connection(self) -> dict[str, Any]:
        try:
            session = await self._get_session()

            async with session.get(
                f"{self.base_url}/v1/models"
            ) as response:

                if response.status != 200:
                    return {
                        "status": "error",
                        "message": f"HTTP {response.status}",
                    }

                data = await response.json()
                models = data.get("data", [])

                return {
                    "status": "ok",
                    "model": models[0].get("id", self.model)
                    if models else self.model,
                }

        except Exception as exc:
            return {
                "status": "error",
                "message": str(exc),
            }
