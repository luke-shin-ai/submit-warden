"""Parsing a frozen notice snapshot.

Submit Warden never scrapes a live page during a run. The page is captured
once into a snapshot file (HTML with `data-sw-*` markers, or JSON) and every
judgement is made against that file and its hash. The competition rules put
live integration and local event replay on the same footing, and a snapshot
keeps the decision reproducible after the page changes.

Snapshot format (HTML):

    <h1 data-sw="title">...</h1>
    <p data-sw="deadline" data-iso="2026-12-19T20:00:00+09:00">...</p>
    <ul data-sw="eligibility"><li>...</li></ul>
    <ul data-sw="required-fields"><li>...</li></ul>
    <div data-sw="body"><p>...</p></div>
    <a data-sw="source-url">...</a>
"""

from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path

from .models import Notice


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str]):
        self.tag = tag
        self.attrs = attrs
        self.children: list["_Node | str"] = []


class _TreeBuilder(HTMLParser):
    VOID = {"br", "img", "meta", "link", "hr", "input"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {})
        self._stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {k: (v or "") for k, v in attrs})
        self._stack[-1].children.append(node)
        if tag not in self.VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {k: (v or "") for k, v in attrs})
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)


# Public helpers. The notice parser and the live page adapters both walk real
# HTML, so the tree walker lives here once instead of in two places.
HtmlNode = _Node


def parse_html_tree(text: str) -> _Node:
    builder = _TreeBuilder()
    builder.feed(text)
    return builder.root


def iter_nodes(root: _Node):
    yield from _iter_nodes(root)


def node_text(node: _Node, keep_breaks: bool = False) -> str:
    return _text(node, keep_breaks=keep_breaks)


def find_nodes(root: _Node, tag: str | None = None, class_name: str | None = None,
               element_id: str | None = None):
    """Every descendant that matches, in document order."""
    for node in _iter_nodes(root):
        if tag and node.tag != tag:
            continue
        if class_name and class_name not in (node.attrs.get("class") or "").split():
            continue
        if element_id and node.attrs.get("id") != element_id:
            continue
        yield node


def _iter_nodes(node: _Node):
    yield node
    for child in node.children:
        if isinstance(child, _Node):
            yield from _iter_nodes(child)


def _text(node: _Node, keep_breaks: bool = False) -> str:
    parts: list[str] = []

    def walk(current: _Node) -> None:
        for child in current.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                if keep_breaks and child.tag in {"p", "div", "li", "br"}:
                    parts.append("\n")
                walk(child)
                if keep_breaks and child.tag in {"p", "div", "li"}:
                    parts.append("\n")

    walk(node)
    raw = "".join(parts)
    if keep_breaks:
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)
    return " ".join(raw.split())


def _find(root: _Node, field: str) -> _Node | None:
    for node in _iter_nodes(root):
        if node.attrs.get("data-sw") == field:
            return node
    return None


def parse_snapshot_text(text: str, contest_id: str, source_id: str = "notice") -> Notice:
    stripped = text.lstrip()
    if stripped.startswith("{"):
        data = json.loads(text)
        data.setdefault("contest_id", contest_id)
        data.setdefault("source_id", source_id)
        return Notice.from_dict(data)

    builder = _TreeBuilder()
    builder.feed(text)
    root = builder.root

    def scalar(field: str, default: str = "") -> str:
        node = _find(root, field)
        return _text(node) if node else default

    deadline_node = _find(root, "deadline")
    deadline_iso = deadline_node.attrs.get("data-iso", "") if deadline_node else ""
    deadline_text = _text(deadline_node) if deadline_node else ""
    if not deadline_iso:
        raise ValueError("snapshot is missing data-iso on the deadline field")

    eligibility_node = _find(root, "eligibility")
    eligibility = []
    if eligibility_node:
        eligibility = [
            _text(child) for child in eligibility_node.children
            if isinstance(child, _Node) and child.tag == "li" and _text(child)
        ]

    fields_node = _find(root, "required-fields")
    required_fields = []
    if fields_node:
        required_fields = [
            _text(child) for child in fields_node.children
            if isinstance(child, _Node) and child.tag == "li" and _text(child)
        ]

    body_node = _find(root, "body")
    body = _text(body_node, keep_breaks=True) if body_node else ""

    return Notice(
        contest_id=contest_id,
        title=scalar("title"),
        deadline=deadline_iso,
        eligibility=eligibility,
        required_fields=required_fields,
        body=body,
        source_url=scalar("source-url"),
        retrieved_at=scalar("retrieved-at"),
        source_id=source_id,
    )


def parse_snapshot_file(path: str | Path, contest_id: str, source_id: str = "notice") -> Notice:
    text = Path(path).read_text(encoding="utf-8")
    return parse_snapshot_text(text, contest_id=contest_id, source_id=source_id)


def snapshot_label(notice: Notice) -> str:
    """Short human label used in traces and artifacts."""
    text = notice.body.strip().splitlines()[0] if notice.body.strip() else ""
    return f"{notice.title} ({text[:60]})" if text else notice.title
