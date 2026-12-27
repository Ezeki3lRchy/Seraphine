"""Reads and changes single values in the text of League's settings files, and leaves
every other character as it is: unknown keys, order, spacing, line ends.

Two formats:

- ``PersistedSettings.json``: ``{"files": [{"name": "Game.cfg" | "Input.ini", "sections":
  [{"name", "settings": [{"name", "value"}]}]}]}``, every value a string;
- ``game.cfg`` and ``input.ini``: ``[Section]`` lines and ``name=value`` lines.

Text goes in and comes out; a value is found by its position in the text, not by writing
the parsed file again. No Qt, no files.
"""
import json
import re
from collections import namedtuple

from app.common.game_settings_catalog import GAME, INPUT, PAGES, Key

PERSISTED_NAMES = {GAME: "Game.cfg", INPUT: "Input.ini"}

INPUT_SECTIONS = frozenset(
    key.section for groups in PAGES.values() for group in groups for option in group.options
    for key in (option.key, option.smart) if key and key.file == INPUT)

# A JSON value with its place in the text. `value`: dict of name -> _Node, list of _Node,
# or the plain value.
_Node = namedtuple("_Node", "value start end")

_SPACE = re.compile(r"[ \t\r\n]*")
_LINE = re.compile(r"([^\r\n]*)(\r\n|\r|\n|\Z)")
_decode = json.JSONDecoder().raw_decode


def _scan(text, i):
    """The JSON value that starts at ``i``. ``text`` is known to be valid JSON."""
    start = i
    if text[i] not in "{[":
        value, end = _decode(text, i)
        return _Node(value, start, end)

    isObject = text[i] == "{"
    value = {} if isObject else []
    i = _SPACE.match(text, i + 1).end()
    while text[i] not in "}]":
        if isObject:
            name, i = _decode(text, i)
            i = _SPACE.match(text, i).end() + 1  # the colon
            i = _SPACE.match(text, i).end()
        node = _scan(text, i)
        if isObject:
            value[name] = node
        else:
            value.append(node)
        i = _SPACE.match(text, node.end).end()
        if text[i] == ",":
            i = _SPACE.match(text, i + 1).end()

    return _Node(value, start, i + 1)


def _member(node, name, kind):
    member = node.value.get(name) if isinstance(node.value, dict) else None
    if member is None or not isinstance(member.value, kind):
        raise ValueError(f"not a settings file: no {name}")
    return member


def _persisted(text):
    """``(files array, {file: sections array}, {(file, section): settings array},
    {Key: [value node, ...]})``; ValueError when ``text`` has another shape."""
    try:
        json.loads(text.removeprefix("\ufeff"))
        root = _scan(text, _SPACE.match(text, text.startswith("\ufeff")).end())
    except RecursionError:
        raise ValueError("nested too deeply") from None

    files = _member(root, "files", list)
    names = {name.lower(): file for file, name in PERSISTED_NAMES.items()}
    sections, settings, values = {}, {}, {}
    for fileNode in files.value:
        file = names.get(_member(fileNode, "name", str).value.lower())
        if file is None:
            continue
        sections[file] = _member(fileNode, "sections", list)
        for sectionNode in sections[file].value:
            section = _member(sectionNode, "name", str).value
            settings[file, section] = _member(sectionNode, "settings", list)
            for setting in settings[file, section].value:
                key = Key(file, section, _member(setting, "name", str).value)
                values.setdefault(key, []).append(_member(setting, "value", object))

    return files, sections, settings, values


def persistedValues(text):
    """``{Key: value}`` of a ``PersistedSettings.json``; ValueError when it is not one."""
    values = _persisted(text)[3]
    return {key: nodes[-1].value for key, nodes in values.items()
            if isinstance(nodes[-1].value, str)}


def _apply(text, edits):
    """``text`` with each ``(start, end, new)`` replaced. Edits do not overlap; two at the
    same place are written in the order given."""
    out, pos = [], 0
    for start, end, new in sorted(edits, key=lambda edit: edit[:2]):
        out += [text[pos:start], new]
        pos = end
    return "".join(out) + text[pos:]


def editPersisted(text, changes):
    """``text`` with ``changes`` (``{Key: value}``). A setting that is not there is added at
    the end of its section, in the layout of the file."""
    files, sections, settings, values = _persisted(text)
    # the file's own indent and line end ("" on both: everything on one line)
    layout = re.search(r"\{(\r\n|\r|\n)([ \t]*)\"", text)
    eol, unit = layout.groups() if layout else ("", "")

    def write(item, level):
        if not eol:
            return json.dumps(item, ensure_ascii=False)
        body = json.dumps(item, ensure_ascii=False, indent=unit)
        return body.replace("\n", eol + unit * level)

    def append(array, items, level):
        """The edit that adds ``items`` to ``array``, whose items are ``level`` deep."""
        new = ",".join((eol + unit * level if eol else " ") + write(i, level) for i in items)
        if array.value:
            last = array.value[-1].end
            return last, last, "," + new
        return array.start, array.end, "[" + new.lstrip(" ") + (
            eol + unit * (level - 1) if eol else "") + "]"

    edits, added = [], {}
    for key, value in changes.items():
        if key in values:
            edits += [(node.start, node.end, json.dumps(value, ensure_ascii=False))
                      for node in values[key]]
        else:
            added.setdefault(key.file, {}).setdefault(key.section, []).append(
                {"name": key.name, "value": value})

    newFiles = []
    for file, bySection in added.items():
        newSections = []
        for section, items in bySection.items():
            if (file, section) in settings:
                edits.append(append(settings[file, section], items, 6))
            else:
                newSections.append({"name": section, "settings": items})
        if newSections and file in sections:
            edits.append(append(sections[file], newSections, 4))
        elif newSections:
            newFiles.append({"name": PERSISTED_NAMES[file], "sections": newSections})
    if newFiles:
        edits.append(append(files, newFiles, 2))

    return _apply(text, edits)


# (section, name or None for a header, start and end of the value, end of the whole line)
_Line = namedtuple("_Line", "section name start end stop")


def _iniLines(text):
    """The header and value lines of an INI text; ``start:end`` is the value, or an empty
    place at the end of a header."""
    section, pos = None, 0
    while pos < len(text):
        match = _LINE.match(text, pos)
        line, pos = match[1], match.end()
        line = line.removeprefix("\ufeff")
        header = re.fullmatch(r"\s*\[([^\[\]=]+)\]\s*", line)
        if header:
            section = header[1]
            yield _Line(section, None, *[match.end(1)] * 3)
        elif section is not None and "=" in line and line.lstrip()[0] not in ";#":
            name = line.partition("=")[0]
            value = line[len(name) + 1:]
            end = match.end(1) - len(value) + len(value.rstrip())
            yield _Line(section, name.strip(), end - len(value.strip()), end, match.end(1))


def iniValues(text, file=None):
    """``{Key: value}`` of a ``game.cfg`` or ``input.ini``. Without ``file``, the names of
    the sections say which of the two it is."""
    lines = list(_iniLines(text))
    if file is None:
        file = INPUT if any(line.section in INPUT_SECTIONS for line in lines) else GAME
    return {Key(file, line.section, line.name): text[line.start:line.end]
            for line in lines if line.name is not None}


def editIni(text, changes):
    """``text`` with ``changes`` (``{Key: value}``, all of this file). A setting that is not
    there is added at the end of its section."""
    ends, places = {}, {}
    for line in _iniLines(text):
        ends[line.section] = line.stop
        if line.name is not None:
            places.setdefault((line.section, line.name), []).append((line.start, line.end))
    found = re.search(r"\r\n|\r|\n", text)
    eol = found[0] if found else "\r\n"

    edits, added = [], {}
    for key, value in changes.items():
        spans = places.get((key.section, key.name))
        if spans:
            edits += [(*span, value) for span in spans]
        else:
            added.setdefault(key.section, []).append(f"{key.name}={value}")

    tail = []
    for section, lines in added.items():
        if section in ends:
            edits.append((ends[section], ends[section], "".join(eol + line for line in lines)))
        else:
            tail.append(eol.join([f"[{section}]", *lines]))

    text = _apply(text, edits)
    for block in tail:
        body = text.rstrip("\r\n")
        rest = text[len(body):]
        text = body + (eol * 2 if body.strip("\ufeff") else "") + block + (rest if body else "")
    return text


def dropIniLines(text, unwanted):
    """``text`` without the value lines whose ``(section, name)`` is ``unwanted``."""
    out, last, pos = [], 0, 0
    lines = {line.stop: line for line in _iniLines(text)}
    while pos < len(text):
        match = _LINE.match(text, pos)
        pos = match.end()
        line = lines.get(match.end(1))
        if line is not None and line.name is not None and unwanted(line.section, line.name):
            out.append(text[last:match.start()])
            last = pos
    return "".join(out) + text[last:]
