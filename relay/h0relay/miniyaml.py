"""Minimal YAML reader for contracts/vocab.yaml (PyYAML is used instead when installed).

Handles: comments, block mappings, block sequences, flow mappings and flow sequences
(which may span lines), and single- or double-quoted scalars. Every scalar is returned as
a string; vocab.yaml needs nothing else.
"""

from __future__ import annotations


def _strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _depth(text: str) -> int:
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth


def _logical_lines(text: str) -> list:
    out, pending = [], None
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line.strip():
            continue
        if pending is not None:
            pending = (pending[0], pending[1] + " " + line.strip())
        else:
            pending = (len(line) - len(line.lstrip(" ")), line.strip())
        if _depth(pending[1]) <= 0:
            out.append(pending)
            pending = None
    if pending is not None:
        raise ValueError("unbalanced brackets in YAML")
    return out


class _Flow:
    def __init__(self, s: str):
        self.s, self.i = s, 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t":
            self.i += 1

    def value(self, stops: str):
        self.ws()
        ch = self.s[self.i] if self.i < len(self.s) else ""
        if ch == "{":
            return self.mapping()
        if ch == "[":
            return self.sequence()
        if ch in "\"'":
            return self.quoted()
        start = self.i
        while self.i < len(self.s) and self.s[self.i] not in stops:
            self.i += 1
        return self.s[start:self.i].strip()

    def quoted(self):
        q = self.s[self.i]
        self.i += 1
        start = self.i
        while self.s[self.i] != q:
            self.i += 1
        val = self.s[start:self.i]
        self.i += 1
        return val

    def sequence(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.s[self.i] == "]":
                self.i += 1
                return out
            out.append(self.value(",]"))
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1

    def mapping(self):
        self.i += 1
        out = {}
        while True:
            self.ws()
            if self.s[self.i] == "}":
                self.i += 1
                return out
            key = self.value(":")
            self.i += 1  # ':'
            out[key] = self.value(",}")
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1


def _scalar(text: str):
    text = text.strip()
    if text[:1] in "[{\"'":
        return _Flow(text).value("")
    return text


def _split_key(text: str):
    if text[:1] in "\"'":
        f = _Flow(text)
        key = f.quoted()
        rest = text[f.i:].lstrip()
        return key, rest[1:].strip()
    key, _, rest = text.partition(":")
    return key.strip(), rest.strip()


def _block(lines, i, indent):
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        out = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
            item = lines[i][1][1:].strip()
            i += 1
            if item:
                out.append(_scalar(item))
            else:
                val, i = _block(lines, i, lines[i][0])
                out.append(val)
        return out, i
    out = {}
    while i < len(lines) and lines[i][0] == indent:
        key, rest = _split_key(lines[i][1])
        i += 1
        if rest:
            out[key] = _scalar(rest)
        elif i < len(lines) and (lines[i][0] > indent or (lines[i][0] == indent and lines[i][1].startswith("-"))):
            out[key], i = _block(lines, i, lines[i][0])
        else:
            out[key] = None
    return out, i


def loads(text: str):
    lines = _logical_lines(text)
    if not lines:
        return None
    value, i = _block(lines, 0, lines[0][0])
    if i != len(lines):
        raise ValueError(f"could not parse YAML near logical line {i + 1}")
    return value


def load_yaml(text: str):
    try:
        import yaml  # type: ignore
    except ImportError:
        return loads(text)
    return yaml.safe_load(text)
