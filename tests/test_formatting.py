"""HTML-конвертация ответа модели для Telegram."""

from __future__ import annotations

from chat_bot.formatting import to_telegram_html


def test_escapes_html_special_chars() -> None:
    assert to_telegram_html("a < b & c > d") == "a &lt; b &amp; c &gt; d"


def test_bold_converted() -> None:
    assert to_telegram_html("это **важно**") == "это <b>важно</b>"


def test_inline_code_converted_and_escaped() -> None:
    assert to_telegram_html("вызови `a<b`") == "вызови <code>a&lt;b</code>"


def test_code_block_converted_and_not_formatted_inside() -> None:
    text = "до\n```py\nx = '**not bold**' < 2\n```\nпосле"
    result = to_telegram_html(text)
    assert "<pre>x = &#x27;**not bold**&#x27; &lt; 2</pre>" in result
    assert result.startswith("до\n")
    assert result.endswith("\nпосле")


def test_plain_text_untouched() -> None:
    assert to_telegram_html("просто текст") == "просто текст"
