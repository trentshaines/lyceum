"""Zero-dependency YAML frontmatter parser and lossless Markdown writer.

Supports the subset of YAML used in Obsidian frontmatter and Learning/config.yaml:
- Scalar values (str, int, float, bool, null)
- Inline lists: [a, b, c]
- Block lists of scalars:
    key:
      - item
- Block lists of flat mappings (used for `subskills:`):
    subskills:
      - name: "Example"
        level: 2
        checks: 1

Body content below the closing `---` is preserved verbatim.
"""
from __future__ import annotations

import re
from typing import Any


_KEY_VAL_RE = re.compile(r"^([A-Za-z0-9_\-]+)\s*:\s*(.*)$")


def _parse_scalar(raw: str) -> Any:
    s = raw.strip()
    if s == "" or s in {"null", "Null", "NULL", "~"}:
        return None
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        quote = s[0]
        inner = s[1:-1]
        if quote == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    # Strip inline comments only outside quotes
    if " #" in s:
        s = s.split(" #", 1)[0].strip()
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    if s.startswith("[") and s.endswith("]"):
        return _parse_inline_list(s[1:-1])
    return s


def _parse_inline_list(inner: str) -> list[Any]:
    inner = inner.strip()
    if not inner:
        return []
    items: list[Any] = []
    buf: list[str] = []
    quote: str | None = None
    escape = False
    for ch in inner:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if ch == "\\" and quote == '"':
            buf.append(ch)
            escape = True
            continue
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in {'"', "'"}:
            quote = ch
            buf.append(ch)
        elif ch == ",":
            items.append(_parse_scalar("".join(buf)))
            buf = []
        else:
            buf.append(ch)
    if buf:
        items.append(_parse_scalar("".join(buf)))
    return items


def parse_yaml_mapping(text: str) -> dict[str, Any]:
    """Parse a flat-or-one-level-nested YAML mapping into a Python dict."""
    lines = text.splitlines()
    data: dict[str, Any] = {}
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        m = _KEY_VAL_RE.match(line)
        if not m:
            i += 1
            continue
        key, rest = m.group(1), m.group(2).strip()
        if rest and not rest.startswith("#"):
            data[key] = _parse_scalar(rest)
            i += 1
            continue

        # Look ahead for indented block list or nested mapping
        i += 1
        block: list[tuple[int, str]] = []
        while i < n:
            nxt = lines[i]
            if not nxt.strip() or nxt.lstrip().startswith("#"):
                i += 1
                continue
            indent = len(nxt) - len(nxt.lstrip(" "))
            if indent == 0:
                break
            block.append((indent, nxt.strip()))
            i += 1

        if not block:
            data[key] = None
            continue

        if block[0][1].startswith("-"):
            items: list[Any] = []
            j = 0
            while j < len(block):
                b_indent, b_text = block[j]
                if not b_text.startswith("-"):
                    j += 1
                    continue
                after_dash = b_text[1:].strip()
                kv = _KEY_VAL_RE.match(after_dash)
                if kv:
                    obj: dict[str, Any] = {kv.group(1): _parse_scalar(kv.group(2))}
                    j += 1
                    while j < len(block) and not block[j][1].startswith("-") and block[j][0] > b_indent:
                        sub_kv = _KEY_VAL_RE.match(block[j][1])
                        if sub_kv:
                            obj[sub_kv.group(1)] = _parse_scalar(sub_kv.group(2))
                        j += 1
                    items.append(obj)
                else:
                    items.append(_parse_scalar(after_dash))
                    j += 1
            data[key] = items
        else:
            nested: dict[str, Any] = {}
            for _, b_text in block:
                sub_kv = _KEY_VAL_RE.match(b_text)
                if sub_kv:
                    nested[sub_kv.group(1)] = _parse_scalar(sub_kv.group(2))
            data[key] = nested

    return data


def _format_scalar(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    needs_quote = (
        s == ""
        or s.lower() in {"true", "false", "null", "~"}
        or any(ch in s for ch in [":", "#", "[", "]", "{", "}", ",", '"', "'", "\n"])
        or s.startswith(" ")
        or s.endswith(" ")
        or s.startswith("-")
    )
    if needs_quote:
        escaped = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return s


def dump_yaml_mapping(data: dict[str, Any], key_order: list[str] | None = None) -> str:
    """Serialize a mapping into clean, readable Obsidian-compatible YAML."""
    keys: list[str] = []
    if key_order:
        for k in key_order:
            if k in data:
                keys.append(k)
    for k in data:
        if k not in keys:
            keys.append(k)

    out: list[str] = []
    for k in keys:
        v = data[k]
        if isinstance(v, list):
            if not v:
                out.append(f"{k}: []")
            elif all(isinstance(item, dict) for item in v):
                out.append(f"{k}:")
                for item in v:
                    first = True
                    for ik, iv in item.items():
                        prefix = "  - " if first else "    "
                        out.append(f"{prefix}{ik}: {_format_scalar(iv)}")
                        first = False
            elif all(isinstance(item, (int, float)) for item in v):
                joined = ", ".join(str(x) for x in v)
                out.append(f"{k}: [{joined}]")
            else:
                out.append(f"{k}:")
                for item in v:
                    out.append(f"  - {_format_scalar(item)}")
        elif isinstance(v, dict):
            if not v:
                out.append(f"{k}: {{}}")
            else:
                out.append(f"{k}:")
                for ik, iv in v.items():
                    out.append(f"  {ik}: {_format_scalar(iv)}")
        elif v is None:
            out.append(f"{k}:")
        else:
            out.append(f"{k}: {_format_scalar(v)}")
    return "\n".join(out)


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a Markdown document into (frontmatter_dict, body_text)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text
    yaml_text = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :])
    return parse_yaml_mapping(yaml_text), body


def render_markdown(frontmatter: dict[str, Any], body: str, key_order: list[str] | None = None) -> str:
    """Combine YAML frontmatter and Markdown body without altering the body."""
    yaml_block = dump_yaml_mapping(frontmatter, key_order=key_order)
    return f"---\n{yaml_block}\n---\n{body}"
