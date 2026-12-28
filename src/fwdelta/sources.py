"""Find out where bytes come from: DWARF gives source files, a linker map gives objects and archives."""

from __future__ import annotations

import posixpath
import re
from bisect import bisect_right
from pathlib import Path

from elftools.dwarf.ranges import BaseAddressEntry
from elftools.elf.elffile import ELFFile

from .elf import FirmwareError, Image, Symbol, owned_bytes

NO_FILE = "(no file information)"


class SourceFiles:
    """Maps a symbol to the source file (compile unit) that defines it."""

    def __init__(self, path: Path):
        try:
            with open(path, "rb") as stream:
                elf = ELFFile(stream)
                spans = _dwarf_spans(elf.get_dwarf_info()) if elf.has_dwarf_info() else []
        except Exception:  # broken or unsupported debug information: go on without it
            spans = []
        # The linker leaves the debug info of discarded functions behind at address 0 or 1.
        self._spans = sorted(s for s in spans if s[0] > 1)
        self._starts = [s[0] for s in self._spans]
        self._by_basename: dict[str, set[str]] = {}
        for _, _, file in self._spans:
            self._by_basename.setdefault(posixpath.basename(file), set()).add(file)

    def __bool__(self) -> bool:
        return bool(self._spans)

    def of(self, symbol: Symbol) -> str:
        position = bisect_right(self._starts, symbol.address) - 1
        if position >= 0 and symbol.address < self._spans[position][1]:
            return self._spans[position][2]
        if symbol.file:  # the symbol table knows only the base name
            full = self._by_basename.get(symbol.file, ())
            return next(iter(full)) if len(full) == 1 else symbol.file
        return NO_FILE


def _dwarf_spans(dwarf) -> list[tuple[int, int, str]]:
    ranges = dwarf.range_lists()
    spans = []
    for unit in dwarf.iter_CUs():
        top = unit.get_top_DIE()
        if top.tag != "DW_TAG_compile_unit" or "DW_AT_name" not in top.attributes:
            continue
        file = _unit_name(top)
        base = top.attributes["DW_AT_low_pc"].value if "DW_AT_low_pc" in top.attributes else 0
        if "DW_AT_ranges" in top.attributes:
            offset = top.attributes["DW_AT_ranges"].value
            for entry in ranges.get_range_list_at_offset(offset, cu=unit):
                if isinstance(entry, BaseAddressEntry):
                    base = entry.base_address
                    continue
                start = 0 if getattr(entry, "is_absolute", False) else base
                spans.append((start + entry.begin_offset, start + entry.end_offset, file))
        elif "DW_AT_high_pc" in top.attributes:
            high = top.attributes["DW_AT_high_pc"]
            end = high.value if high.form == "DW_FORM_addr" else base + high.value
            spans.append((base, end, file))
        spans += [(address, address + 1, file) for address in _variables(top, unit)]
    return [s for s in spans if s[0] < s[1]]


def _unit_name(top) -> str:
    name = top.attributes["DW_AT_name"].value.decode("utf-8", "replace")
    if "DW_AT_comp_dir" in top.attributes:
        directory = top.attributes["DW_AT_comp_dir"].value.decode("utf-8", "replace")
        name = name.removeprefix(directory.rstrip("/") + "/")
    name = posixpath.normpath(name.replace("\\", "/"))
    return re.sub(r"^(\.\./)+", "", name)


def _variables(die, unit):
    """Addresses of the variables a compile unit defines, also inside namespaces."""
    for child in die.iter_children():
        if child.tag == "DW_TAG_namespace":
            yield from _variables(child, unit)
        elif child.tag == "DW_TAG_variable":
            location = child.attributes.get("DW_AT_location")
            # 0x03 is DW_OP_addr: the rest of the expression is a plain address.
            if location and isinstance(location.value, list) and location.value[:1] == [0x03]:
                order = "little" if unit.dwarfinfo.config.little_endian else "big"
                size = unit["address_size"]
                yield int.from_bytes(bytes(location.value[1 : 1 + size]), order)


class LinkMap:
    """Input sections from a GNU ld or lld map file: (output section, address, size, object)."""

    def __init__(self, path: Path):
        try:
            text = Path(path).read_text("utf-8", "replace")
        except OSError as error:
            raise FirmwareError(f"{path}: {error.strerror}") from error
        if "\nLinker script and memory map" in text:
            self.inputs = _parse_gnu_map(text)
        elif re.match(r"\s*VMA\s+LMA\s+Size\s+Align\s+Out\s+In\s+Symbol", text):
            self.inputs = _parse_lld_map(text)
        else:
            raise FirmwareError(f"{path}: not a GNU ld or lld map file")

    def owners(self, image: Image) -> list[tuple[str, int, object]]:
        """(object, bytes, section) for every input section that is part of the image."""
        result = []
        for section in image.sections:
            limit = section.address + section.size
            found = sorted(
                (address, -min(address + size, limit), object_file)
                for output, address, size, object_file in self.inputs
                if output == section.name and section.address <= address < limit
            )
            owned = owned_bytes([(start, -end) for start, end, _ in found])
            result += [(o, n, section) for (_, _, o), n in zip(found, owned) if n]
        if image.sections and not result:
            raise FirmwareError(f"the map file does not belong to {image.path}")
        return result


def _parse_gnu_map(text: str) -> list[tuple[str, int, int, str]]:
    inputs = []
    output = pending = ""
    for line in text.split("\nLinker script and memory map", 1)[1].splitlines():
        if line and not line[0].isspace():
            output = line.split()[0]
            continue
        # " .text.main     0x08000040       0x1c main.o"; a long name has its own line.
        match = re.match(r" (\S+)?\s+0x([0-9a-f]+)\s+0x([0-9a-f]+) (\S.*)$", line)
        if match and (match[1] or pending) and not (match[1] or "").startswith("*"):
            inputs.append((output, int(match[2], 16), int(match[3], 16), match[4]))
        name_alone = re.fullmatch(r" [^\s*]\S*", line)
        pending = line.strip() if name_alone else ""
    return inputs


def _parse_lld_map(text: str) -> list[tuple[str, int, int, str]]:
    inputs = []
    output = ""
    for line in text.splitlines()[1:]:
        match = re.match(r"\s*([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+ ( *)(\S.*)$", line)
        if not match:
            continue
        indent, rest = len(match[3]), match[4]
        if indent == 0:
            output = rest
        elif indent == 8 and ":(" in rest:
            object_file = rest.rsplit(":(", 1)[0]
            inputs.append((output, int(match[1], 16), int(match[2], 16), object_file))
    return inputs


def archive_of(object_file: str) -> str:
    """'lib/libc.a(memcpy.o)' -> 'libc.a'; a plain object file is not in an archive."""
    match = re.fullmatch(r"(.*)\([^()]*\)", object_file)
    return posixpath.basename(match[1].replace("\\", "/")) if match else "(not in an archive)"
