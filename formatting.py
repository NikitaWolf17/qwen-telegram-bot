"""Преобразование Markdown в безопасный Telegram HTML."""

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

import markdown


class Node:
    def __init__(self, tag="", attrs=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.children = []


class TreeParser(HTMLParser):
    VOID = {"br", "hr", "img"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def plain(node):
    if isinstance(node, str):
        return node
    if node.tag == "img":
        return node.attrs.get("alt", "")
    return "".join(plain(child) for child in node.children)


def safe_url(url):
    try:
        parsed = urlparse(url)
        return url if parsed.scheme in ("http", "https") and parsed.netloc else None
    except ValueError:
        return None


def render_table(node):
    rows = []

    def walk(n):
        if isinstance(n, Node):
            if n.tag == "tr":
                rows.append(n)
            else:
                for child in n.children:
                    walk(child)

    walk(node)
    if not rows:
        return ""

    headers = []
    for child in rows[0].children:
        if isinstance(child, Node) and child.tag in ("th", "td"):
            headers.append(plain(child).strip())

    start = 1 if rows[0].children and any(
        isinstance(c, Node) and c.tag == "th" for c in rows[0].children
    ) else 0

    result = []
    for row in rows[start:]:
        cells = [
            plain(c).strip()
            for c in row.children
            if isinstance(c, Node) and c.tag in ("td", "th")
        ]
        if not cells:
            continue
        if headers:
            lines = [
                f"<b>{html.escape(headers[i])}:</b> {html.escape(value)}"
                for i, value in enumerate(cells)
                if value and i < len(headers)
            ]
            if lines:
                result.append("\n".join(lines))
        else:
            result.append(" | ".join(html.escape(v) for v in cells if v))
    return "\n\n".join(result)



def render(node):
    if isinstance(node, str):
        return html.escape(node, quote=False)

    tag = node.tag

    if tag == "table":
        return "\n" + render_table(node) + "\n"

    if tag == "pre":
        return "\n<pre>" + html.escape(plain(node)) + "</pre>\n"

    children = "".join(render(c) for c in node.children)

    if tag in ("root", "div", "span", "tbody", "thead", "tfoot"):
        return children

    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return "\n<b>" + children.strip() + "</b>\n\n"

    if tag in ("strong", "b"):
        return "<b>" + children + "</b>"
    if tag in ("em", "i"):
        return "<i>" + children + "</i>"
    if tag in ("del", "s", "strike"):
        return "<s>" + children + "</s>"
    if tag == "code":
        return "<code>" + html.escape(plain(node)) + "</code>"
    if tag == "a":
        url = safe_url(node.attrs.get("href", ""))
        if url:
            return '<a href="' + html.escape(url, quote=True) + '">' + children + "</a>"
        return children
    if tag == "img":
        return html.escape(node.attrs.get("alt", ""))
    if tag == "br":
        return "\n"
    if tag == "hr":
        return "\n──────────\n\n"
    if tag == "p":
        return children.strip() + "\n\n"
    if tag == "blockquote":
        return "\n│ " + children.strip().replace("\n", "\n│ ") + "\n\n"
    if tag in ("ul", "ol"):
        return "\n" + children + "\n"
    if tag == "li":
        return "• " + children.strip() + "\n"

    return children

def _split_html(value, limit=4000):
    """Делит HTML на сообщения, закрывая и повторно открывая теги."""
    tokens = re.findall(r"<[^>]+>|&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);|[\s\S]", value)
    chunks = []
    current = ""
    stack = []

    def closing():
        return "".join(f"</{tag}>" for tag, _ in reversed(stack))

    def opening():
        return "".join(
            f'<{tag}{attrs}>' for tag, attrs in stack
        )

    for token in tokens:
        if token.startswith("<"):
            if token.startswith("</"):
                name = re.match(r"</([a-zA-Z0-9]+)", token)
                if name:
                    for i in range(len(stack) - 1, -1, -1):
                        if stack[i][0] == name.group(1):
                            del stack[i:]
                            break
            else:
                match = re.match(r"<([a-zA-Z0-9]+)(.*?)>", token)
                if match and not token.endswith("/>") and match.group(1) not in ("br", "hr"):
                    stack.append((match.group(1), match.group(2)))
            current += token
            continue

        if len(current) + len(token) + len(closing()) > limit and current:
            chunks.append(current + closing())
            current = opening()

        current += token

    if current:
        chunks.append(current + closing())

    return chunks or [""]




def format_markdown(text, limit=4000):
    """Возвращает список HTML-сообщений для Telegram."""
    if not text:
        return [""]

    text = re.sub(
        r"~~(.+?)~~",
        lambda m: "<del>" + html.escape(m.group(1)) + "</del>",
        text,
        flags=re.DOTALL,
    )

    converted = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "sane_lists"],
    )

    parser = TreeParser()
    parser.feed(converted)
    result = render(parser.root).strip()

    # Не более одной пустой строки между блоками.
    result = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", result)

    return _split_html(result, limit)
