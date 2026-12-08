"""Hold the hand-maintained catalogue together and compile it for Django.

GNU gettext is not installed on the development host or in the image, and this is the only
artifact that needs ``msgfmt``, so both halves of its job are done here: every entry has to be
translated with the same placeholders as its source, and the binary catalogue Django reads is
written with the standard library.
"""

import argparse
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "locale"
PLACEHOLDER = re.compile(r"%\((\w+)\)([sd])|%([sd])|\{(\w+)\}")
PLURAL_COUNT = re.compile(r"nplurals\s*=\s*(\d+)")
DEFAULT_PLURALS = 2
MO_MAGIC = 0x950412DE
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


def catalogue_paths() -> list[Path]:
    return sorted(SOURCE_DIR.glob("*/LC_MESSAGES/*.po"))


def _unquote(text: str) -> str:
    raw = "".join(QUOTED.findall(text))
    return re.sub(r"\\(.)", lambda match: ESCAPES.get(match.group(1), match.group(1)), raw)


class Entry:
    def __init__(self):
        self.msgid = ""
        self.msgid_plural = ""
        self.msgstr = ""
        self.msgstr_plural: dict[int, str] = {}
        self.fuzzy = False
        self.obsolete = False
        self.line = 0

    @property
    def text(self) -> str:
        """The msgid as written in the source, one line, so a report can quote it."""
        return self.msgid.replace("\n", "\\n")


def parse(source: Path) -> tuple[list[Entry], dict[str, str]]:
    """Return every entry and the header fields of one catalogue."""
    entries: list[Entry] = []
    header: dict[str, str] = {}
    entry = Entry()
    field = None
    header_seen = False
    pending_fuzzy = False

    def flush():
        nonlocal entry, header_seen
        if entry.msgid or entry.msgstr or entry.msgstr_plural:
            if not entry.msgid and not header_seen:
                for line in entry.msgstr.splitlines():
                    key, _, value = line.partition(": ")
                    if key:
                        header[key] = value
                header_seen = True
            else:
                entries.append(entry)
        entry = Entry()

    for number, raw in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            flush()
            field = None
            continue
        if line.startswith("#~"):
            entry.obsolete = True
            field = None
            continue
        if line.startswith("#"):
            if line.startswith("#, fuzzy") or ", fuzzy" in line:
                pending_fuzzy = True
            continue
        if not entry.line:
            entry.line = number
        if line.startswith("msgid_plural"):
            field = "plural"
            entry.msgid_plural = _unquote(line)
        elif line.startswith("msgid"):
            if entry.msgid or entry.msgstr or entry.msgstr_plural:
                flush()
                entry.line = number
            entry.fuzzy = pending_fuzzy
            pending_fuzzy = False
            field = "id"
            entry.msgid = _unquote(line)
        elif line.startswith("msgstr["):
            index = int(line[line.index("[") + 1 : line.index("]")])
            field = ("str", index)
            entry.msgstr_plural[index] = entry.msgstr_plural.get(index, "") + _unquote(line)
        elif line.startswith("msgstr"):
            field = "str"
            entry.msgstr = _unquote(line)
        elif line.startswith("msgctxt"):
            field = None
        elif line.startswith('"') and field is not None:
            if field == "id":
                entry.msgid += _unquote(line)
            elif field == "plural":
                entry.msgid_plural += _unquote(line)
            elif field == "str":
                entry.msgstr += _unquote(line)
            else:
                _, index = field
                entry.msgstr_plural[index] += _unquote(line)
        else:
            raise ValueError(f"{source}: {number}: cannot read {line!r}")
    flush()
    return entries, header


def _placeholders(text: str) -> tuple[frozenset[tuple[str, str, str]], tuple[str, ...]]:
    named = set()
    positional = []
    for match in PLACEHOLDER.finditer(text):
        if match.group(1):
            named.add(("%", match.group(1), match.group(2)))
        elif match.group(3):
            positional.append(match.group(3))
        else:
            named.add(("{", match.group(4), ""))
    return frozenset(named), tuple(positional)


def entry_problems(entry: Entry, plurals: int = DEFAULT_PLURALS) -> list[str]:
    if entry.obsolete:
        return []
    reasons = []
    if entry.fuzzy:
        reasons.append("fuzzy")
    if not entry.msgid_plural:
        if not entry.msgstr.strip():
            reasons.append("untranslated")
        elif _placeholders(entry.msgstr) != _placeholders(entry.msgid):
            reasons.append("different placeholders")
        return reasons
    forms = sorted(entry.msgstr_plural.items())
    if not forms:
        reasons.append("no plural forms")
    else:
        required = set(range(plurals))
        present = {index for index, _ in forms}
        for number in sorted(required - present):
            reasons.append(f"plural form {number} is missing")
        for number in sorted(present - required):
            reasons.append(f"plural form {number} is unexpected")
    for index, text in forms:
        source = entry.msgid if index == 0 else entry.msgid_plural
        if not text.strip():
            reasons.append(f"plural form {index} is empty")
        elif _placeholders(text) != _placeholders(source):
            reasons.append(f"plural form {index} has different placeholders")
    return reasons


def plural_forms(header: dict[str, str]) -> int:
    match = PLURAL_COUNT.search(header.get("Plural-Forms", ""))
    if not match:
        return DEFAULT_PLURALS
    count = int(match.group(1))
    return count if count > 0 else DEFAULT_PLURALS


def catalogue_problems(source: Path) -> list[str]:
    entries, header = parse(source)
    plurals = plural_forms(header)
    label = source.relative_to(ROOT) if source.is_relative_to(ROOT) else source
    problems = []
    seen = set()
    for entry in entries:
        if entry.msgid in seen:
            problems.append(f"{label}: {entry.text!r} appears twice")
        seen.add(entry.msgid)
        reasons = entry_problems(entry, plurals)
        if reasons:
            problems.append(f"{label}: {entry.text!r} is {', '.join(reasons)}")
    return problems


def _catalogue_pairs(source: Path) -> dict[str, str]:
    """The mapping Django loads: the msgid (or its plural form) to one string."""
    entries, _ = parse(source)
    pairs = {"": "Content-Type: text/plain; charset=utf-8\n"}
    for entry in entries:
        if entry.obsolete or not entry.msgid:
            continue
        if entry.msgid_plural:
            singular = entry.msgstr_plural.get(0, "")
            plural = entry.msgstr_plural.get(1, "")
            pairs[entry.msgid] = singular
            pairs[entry.msgid_plural] = plural
            pairs[f"{entry.msgid}\x00{entry.msgid_plural}"] = f"{singular}\x00{plural}"
        else:
            pairs[entry.msgid] = entry.msgstr
    return pairs


def write_mo(pairs: dict[str, str], destination: Path) -> None:
    """The .mo layout: sorted keys, one offset table for keys and one for values."""
    keys = sorted(pairs)
    values = [pairs[key] for key in keys]
    encoded_keys = [key.encode("utf-8") for key in keys]
    encoded_values = [value.encode("utf-8") for value in values]
    count = len(keys)
    key_table = 28
    value_table = key_table + 8 * count
    offset = value_table + 8 * count

    key_entries = bytearray()
    value_entries = bytearray()
    key_blob = bytearray()
    value_blob = bytearray()
    for encoded in encoded_keys:
        key_entries += struct.pack("<ii", len(encoded), offset + len(key_blob))
        key_blob += encoded + b"\x00"
    for encoded in encoded_values:
        value_entries += struct.pack("<ii", len(encoded), offset + len(key_blob) + len(value_blob))
        value_blob += encoded + b"\x00"

    data = (
        struct.pack("<Iiiiiii", MO_MAGIC, 0, count, key_table, value_table, 0, 0)
        + bytes(key_entries)
        + bytes(value_entries)
        + bytes(key_blob)
        + bytes(value_blob)
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)


def compile_catalogs(output: Path | None = None) -> list[Path]:
    sources = catalogue_paths()
    if not sources:
        raise ValueError("No translation catalogue found under locale/.")
    destination_root = SOURCE_DIR if output is None else output
    written = []
    for source in sources:
        problems = catalogue_problems(source)
        if problems:
            raise ValueError("The translation catalogue is incomplete:\n" + "\n".join(problems))
        destination = destination_root / source.relative_to(SOURCE_DIR).with_suffix(".mo")
        write_mo(_catalogue_pairs(source), destination)
        written.append(destination)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="report incomplete entries and write nothing"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        metavar="DIR",
        help="write each .mo under DIR instead of beside the .po it came from",
    )
    arguments = parser.parse_args(argv)
    if arguments.check:
        sources = catalogue_paths()
        if not sources:
            print("No translation catalogue found under locale/.", file=sys.stderr)
            return 1
        problems = [problem for source in sources for problem in catalogue_problems(source)]
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1
        print("Translation catalogue is complete.")
        return 0
    try:
        written = compile_catalogs(output=arguments.output)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    for path in written:
        print(f"Compiled {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
