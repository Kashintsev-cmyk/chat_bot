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
    # Кавычки внутри <pre> не экранируются: text-node внутри <pre> их не
    # требует, а &#x27; только засоряет вывод.
    assert (
        "<pre><code class=\"language-py\">x = '**not bold**' &lt; 2</code></pre>"
        in result
    )
    assert result.startswith("до\n")
    assert result.endswith("\nпосле")


def test_plain_text_untouched() -> None:
    assert to_telegram_html("просто текст") == "просто текст"


# ---------- код: язык и содержимое ----------


def test_code_block_language_goes_to_class() -> None:
    """Язык — в class="language-X", а не первой строкой тела.

    Регресс: `_CODE_BLOCK` был ленивым, info всегда пустым, и `bash` уезжал
    в тело: блок рендерился как `<pre>bash\nls -la</pre>`.
    """
    assert to_telegram_html("```bash\nls -la\n```") == (
        '<pre><code class="language-bash">ls -la</code></pre>'
    )


def test_one_line_code_block_keeps_content() -> None:
    """Регресс: ```bash ls -la``` отдавал ПУСТОЙ `<pre></pre>`.

    `[^\\n]*` жадно съедал `bash ls -la` как «язык», и содержимое терялось.
    """
    result = to_telegram_html("```bash ls -la```")
    assert "ls -la" in result, "содержимое однострочного блока потерялось"
    assert result == '<pre><code class="language-bash">ls -la</code></pre>'


def test_code_block_without_language_has_no_class() -> None:
    assert to_telegram_html("```\nls\n```") == "<pre>ls</pre>"


def test_code_block_keeps_markdown_inside() -> None:
    """Внутри блока кода разметка не действует — иначе звёздочки съедались."""
    result = to_telegram_html("```\n**not bold** и `not code`\n```")
    assert "**not bold**" in result
    assert "`not code`" in result
    assert "<b>" not in result


# ---------- прочая разметка ----------


def test_heading_becomes_bold() -> None:
    assert to_telegram_html("## Заголовок") == "<b>Заголовок</b>"


def test_bullet_list_becomes_bullets() -> None:
    assert to_telegram_html("- пункт 1\n- пункт 2") == "• пункт 1\n• пункт 2"


def test_nested_bullets_keep_indent() -> None:
    assert to_telegram_html("- внешний\n  - вложенный") == "• внешний\n  • вложенный"


def test_quote_becomes_blockquote() -> None:
    result = to_telegram_html("> цитата\n> вторая строка")
    assert result == "<blockquote>цитата\nвторая строка</blockquote>"


def test_italic_converted() -> None:
    assert to_telegram_html("*курсив*") == "<i>курсив</i>"


def test_markdown_link_converted() -> None:
    assert to_telegram_html("[ссылка](https://e.com)") == (
        '<a href="https://e.com">ссылка</a>'
    )


def test_link_ampersand_not_double_escaped() -> None:
    """URL с `&` не должен превратиться в `&amp;amp;` — ссылка вела бы в никуда."""
    result = to_telegram_html("[a](https://e.com/x?a=1&b=2)")
    assert result == '<a href="https://e.com/x?a=1&amp;b=2">a</a>'


# ---------- защита от ложных срабатываний ----------


def test_underscore_names_are_not_italic() -> None:
    """`read_file`, `snake_case`, `__init__.py` — это код, а не курсив.

    Подчёркивания как маркер курсива (markdown `_text_`) сознательно не
    поддерживаются: в ответах про код таких имён больше, чем настоящего
    курсива, и любой такой текст ломался бы.
    """
    for text in ("read_file", "snake_case_name", "__init__.py", "a_b_c"):
        assert to_telegram_html(text) == text


def test_multiplication_stars_are_not_italic() -> None:
    assert to_telegram_html("2*3*4") == "2*3*4"
