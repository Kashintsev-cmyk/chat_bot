"""Проба reasoning_effort у RouterAI: влияет ли параметр на ответ.

Запуск на сервере из каталога проекта (положите файл в scripts/):
    PYTHONPATH=. .venv/bin/python scripts/probe_reasoning.py [model_id ...]

Без аргументов проверяет все модели из chat_bot.models. Для каждого уровня
печатает статус, время, токены ответа, reasoning_tokens и длину текста
рассуждения. Уровень "bogus" заведомо неверный: если провайдер отвечает 400,
параметр разбирается; если 200 — он молча игнорируется.

Переменные окружения:
    PROBE_LEVELS  уровни через запятую (по умолчанию none,low,high,max,bogus)
    PROBE_RUNS    сколько раз повторить каждый запрос (по умолчанию 1)
"""

from __future__ import annotations

import os
import sys
import time

from dotenv import load_dotenv
from openai import OpenAI

from chat_bot.models import MODEL_IDS

DEFAULT_LEVELS = "none,low,high,max,bogus"
PROMPT = (
    "Найди наименьшее натуральное n, для которого n! делится на 10^12. "
    "Ответь одним числом."
)


def probe(client: OpenAI, model: str, level: str) -> str:
    started = time.monotonic()
    status, out, reasoning_tokens, reasoning_chars = "200", 0, 0, 0
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": PROMPT}],
            max_tokens=1500,
            extra_body={"reasoning_effort": level},
        )
        usage = response.usage
        if usage is not None:
            out = usage.completion_tokens
            details = getattr(usage, "completion_tokens_details", None)
            reasoning_tokens = getattr(details, "reasoning_tokens", 0) or 0
        extra = response.choices[0].message.model_extra or {}
        text = extra.get("reasoning") or extra.get("reasoning_content") or ""
        reasoning_chars = len(text)
    except Exception as exc:
        status = str(getattr(exc, "status_code", "ERR"))
    elapsed = time.monotonic() - started
    return (
        f"{model:34} {level:6} {status:>6} {elapsed:5.1f} {out:5d} "
        f"{reasoning_tokens:5d} {reasoning_chars:5d}"
    )


def main() -> None:
    load_dotenv()
    client = OpenAI(
        api_key=os.environ["ROUTERAI_API_KEY"],
        base_url=os.environ.get("ROUTERAI_BASE_URL", "https://routerai.ru/api/v1"),
    )
    models = sys.argv[1:] or list(MODEL_IDS)
    levels = os.environ.get("PROBE_LEVELS", DEFAULT_LEVELS).split(",")
    runs = int(os.environ.get("PROBE_RUNS", "1"))
    header = f"{'model':34} {'level':6} {'status':>6} {'sec':>5} {'out':>5} {'reas':>5} {'text':>5}"
    print(header)
    for model in models:
        for level in levels:
            for _ in range(runs):
                print(probe(client, model, level))


if __name__ == "__main__":
    main()
