"""Budowa wiadomości z odpowiedzi IMAP BODYSTRUCTURE: części, ich typy i nazwy plików.

Dzięki niej można pobrać z serwera sam tekst dużej wiadomości, a załączniki później.
"""

import email
import re
from dataclasses import dataclass
from itertools import takewhile

TOKEN_RE = re.compile(rb'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|\{(\d+)\}|([^\s()"{]+))')
SIZE_RE = re.compile(rb"\bRFC822\.SIZE (\d+)")


@dataclass(frozen=True)
class Part:
    section: str  # np. "1.2", do pobrania przez BODY[1.2]
    content_type: str  # małymi literami, np. "text/html"
    encoding: str  # np. "base64"
    size: int  # rozmiar w postaci zakodowanej, jak podaje serwer
    headers: bytes  # nagłówki odtworzone z budowy, do rozpoznania pliku i zestawu znaków


def parse_size(data):
    """Rozmiar całej wiadomości z odpowiedzi FETCH RFC822.SIZE albo None."""
    match = SIZE_RE.search(_joined(data))
    return int(match.group(1)) if match else None


def parse_parts(data):
    """Zwraca listę części z odpowiedzi FETCH BODYSTRUCTURE albo None, gdy jej nie ma."""
    tokens = _tokens(data)
    for index, token in enumerate(tokens):
        if token == b"BODYSTRUCTURE" and tokens[index + 1 : index + 2] == ["("]:
            structure, _end = _read_list(tokens, index + 2)
            parts = []
            try:
                _collect(structure, "", parts)
            except (IndexError, TypeError, ValueError):
                return None
            return parts
    return None


def _joined(data):
    return b" ".join(item[0] if isinstance(item, tuple) else item for item in data if item)


def _tokens(data):
    """Słowa odpowiedzi; literały {n} imaplib podaje osobno, więc wstawiamy je jako tekst."""
    tokens = []
    for item in data:
        if not item:
            continue
        chunk, literal = (item[0], item[1]) if isinstance(item, tuple) else (item, None)
        position = 0
        while position < len(chunk):
            match = TOKEN_RE.match(chunk, position)
            if match is None or match.end() == position:
                break
            position = match.end()
            opening, closing, quoted, literal_size, atom = match.groups()
            if opening:
                tokens.append("(")
            elif closing:
                tokens.append(")")
            elif quoted is not None:
                tokens.append(re.sub(rb"\\(.)", rb"\1", quoted))
            elif literal_size is not None:
                tokens.append(literal or b"")
                literal = None
            elif atom is not None:
                tokens.append(None if atom.upper() == b"NIL" else atom)
    return tokens


def _read_list(tokens, index):
    items = []
    while index < len(tokens):
        token = tokens[index]
        if token == "(":
            inner, index = _read_list(tokens, index + 1)
            items.append(inner)
        elif token == ")":
            return items, index + 1
        else:
            items.append(token)
            index += 1
    return items, index


def _text(value):
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else ""


def _collect(node, section, parts):
    if node and isinstance(node[0], list):
        # Część złożona: najpierw kolejne części, potem podtyp i dane dodatkowe.
        children = list(takewhile(lambda child: isinstance(child, list), node))
        for number, child in enumerate(children, start=1):
            _collect(child, f"{section}.{number}" if section else str(number), parts)
        return
    parts.append(_single_part(node, section or "1"))


def _single_part(node, section):
    main = _text(node[0]).lower()
    sub = _text(node[1]).lower() if len(node) > 1 else ""
    params = node[2] if len(node) > 2 and isinstance(node[2], list) else []
    content_id = _text(node[3]) if len(node) > 3 else ""
    encoding = _text(node[5]).lower() if len(node) > 5 else "7bit"
    try:
        size = int(node[6]) if len(node) > 6 and node[6] is not None else 0
    except (TypeError, ValueError):
        size = 0
    content_type = f"{main}/{sub}"
    # Tekst ma po rozmiarze liczbę wierszy, a list w liście jeszcze kopertę i budowę.
    if main == "text":
        extension_start = 8
    elif content_type == "message/rfc822":
        extension_start = 10
    else:
        extension_start = 7
    disposition = node[extension_start + 1] if len(node) > extension_start + 1 else None
    lines = [f"Content-Type: {content_type}{_params(params)}"]
    if isinstance(disposition, list) and disposition:
        extra = disposition[1] if len(disposition) > 1 else None
        extra = extra if isinstance(extra, list) else []
        kind = _text(disposition[0]).lower()
        lines.append(f"Content-Disposition: {kind}{_params(extra)}")
    if content_id:
        lines.append(f"Content-ID: {content_id}")
    lines.append(f"Content-Transfer-Encoding: {encoding}")
    headers = "\r\n".join(lines).encode("utf-8") + b"\r\n"
    return Part(section, content_type, encoding, size, headers)


def _params(values):
    pairs = []
    for name, value in zip(values[0::2], values[1::2]):
        name = _text(name)
        value = _text(value).replace("\\", "\\\\").replace('"', '\\"')
        if name:
            pairs.append(f'; {name}="{value}"')
    return "".join(pairs)


def part_message(part, payload=b""):
    """Część jako wiadomość email, z której moduł email odczyta nazwę pliku i treść."""
    return email.message_from_bytes(part.headers + b"\r\n" + payload)
