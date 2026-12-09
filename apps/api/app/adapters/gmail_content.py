"""Bounded conversion of untrusted Gmail body formats to inert text."""

import base64
import binascii
import re
from email import policy
from email.errors import MessageError
from email.message import MIMEPart
from email.parser import BytesParser
from html.parser import HTMLParser

MAX_BODY = 64 * 1024


def excerpt(value: str, limit: int = 360) -> str:
    sanitized = "".join(
        char if char.isprintable() and not 0xD800 <= ord(char) <= 0xDFFF else " "
        for char in value[:MAX_BODY]
    )
    text = " ".join(sanitized.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class _PlainHTML(HTMLParser):
    _hidden = {"script", "style", "template", "head", "noscript", "svg", "iframe", "object"}
    _blocks = {"br", "div", "p", "li", "td", "tr", "blockquote", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._hidden:
            self.hidden.append(tag)
        elif not self.hidden and tag in self._blocks:
            self.output.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self.hidden and tag in self._blocks:
            self.output.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif not self.hidden and tag in self._blocks:
            self.output.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.output.append(data)


def html_excerpt(value: str) -> str:
    parser = _PlainHTML()
    try:
        parser.feed(value[:MAX_BODY])
        parser.close()
    except (AssertionError, ValueError):
        return ""
    return excerpt("".join(parser.output))


def mime_excerpt(value: str) -> str:
    if len(value) > 4 * ((MAX_BODY + 2) // 3) or not re.fullmatch(r"[\w-]+={0,2}", value, re.ASCII):
        return ""
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        if len(raw) > MAX_BODY:
            return ""
        message = BytesParser(policy=policy.default).parsebytes(raw)
        pending: list[tuple[MIMEPart[object, object], int]] = [(message, 0)]
        visited = 0
        plain: list[str] = []
        html: list[str] = []
        while pending and visited < 64:
            part, depth = pending.pop()
            visited += 1
            if depth > 12 or part.get_content_disposition() == "attachment" or part.get_filename():
                continue
            if part.get_content_maintype() == "multipart":
                pending.extend((child, depth + 1) for child in reversed(list(part.iter_parts())))
                continue
            media_type = part.get_content_type()
            if media_type in {"text/plain", "text/html"}:
                content = part.get_content(errors="replace")
                if isinstance(content, str) and content.strip():
                    if media_type == "text/plain":
                        plain.append(content)
                    else:
                        html.append(html_excerpt(content))
        return excerpt(" ".join(plain or html))
    except (binascii.Error, MessageError, LookupError, RecursionError, ValueError, TypeError):
        return ""
