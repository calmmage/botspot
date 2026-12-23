"""Split Telegram HTML by visible UTF-16 length, keeping each chunk independently valid."""
from html import escape
from html.parser import HTMLParser


class _Chunks(HTMLParser):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit
        self.parts = []
        self.tags = []
        self.buffer = []
        self.units = 0
        self.emitted = 0

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, self.get_starttag_text()))

    def handle_endtag(self, tag):
        if not self.tags or self.tags[-1][0] != tag:
            raise ValueError(f"Unbalanced Telegram HTML: {tag}")
        if self.emitted == len(self.tags):
            self.buffer.append(f"</{tag}>")
            self.emitted -= 1
        self.tags.pop()

    def flush(self):
        if self.units:
            suffix = "".join(f"</{tag}>" for tag, _ in reversed(self.tags[: self.emitted]))
            self.parts.append("".join(self.buffer) + suffix)
            self.buffer.clear()
            self.units = self.emitted = 0

    def handle_data(self, data):
        if any(tag == "tg-emoji" for tag, _ in self.tags):
            if self.units + len(data.encode("utf-16-le")) // 2 > self.limit:
                self.flush()
        for char in data:
            length = 2 if ord(char) > 0xffff else 1
            if self.units + length > self.limit:
                self.flush()
            self.buffer.extend(start for _, start in self.tags[self.emitted:])
            self.emitted = len(self.tags)
            self.buffer.append(escape(char, quote=False))
            self.units += length


def split_telegram_html(text, limit):
    parser = _Chunks(limit)
    parser.feed(text)
    parser.close()
    if parser.tags:
        raise ValueError("Unclosed Telegram HTML tag")
    parser.flush()
    return parser.parts
