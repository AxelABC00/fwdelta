"""Group the bytes of an image, and match the groups of two builds with each other."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .elf import FirmwareError, Image
from .sources import LinkMap, SourceFiles, archive_of

GROUPINGS = ("symbol", "file", "object", "archive", "section")

# Endings that compilers add to a name. The numbers change from build to build.
_CLONE = re.compile(
    r"(?<=.)(?:\.(?:constprop|isra|part|cold|lto_priv|localalias|llvm|__uniq)(?:\.\d+)*|\.\d+)+$"
)
_RUST_HASH = re.compile(r"17h[0-9a-f]{16}E$")  # legacy Rust mangling ends in a build hash


@dataclass
class Group:
    """Bytes that belong together: a symbol with its compiler clones, a file, an archive..."""

    name: str
    flash: int = 0
    ram: int = 0
    where: str | None = None  # file of a static symbol, object file, or why a section counts
    members: list[str] = field(default_factory=list)  # symbol names behind this group
    aliases: list[str] = field(default_factory=list)

    def add(self, flash: int, ram: int) -> None:
        self.flash += flash
        self.ram += ram


def base_name(name: str) -> str:
    """'scale.constprop.0' -> 'scale', 'buffer.1234' -> 'buffer'."""
    return _RUST_HASH.sub("E", _CLONE.sub("", name))


def group(image: Image, by: str, link_map: LinkMap | None = None) -> dict[tuple, Group]:
    """All groups of an image. Bytes that nobody claims are not in the result."""
    if by in ("object", "archive") and link_map is None:
        raise FirmwareError(f"grouping by {by} needs the linker's map file (-Wl,-Map=out.map)")
    groups: dict[tuple, Group] = {}

    if by == "symbol":
        return _symbol_groups(image, link_map)
    if by == "section":
        for s in image.sections:
            found = groups.setdefault((s.name,), Group(s.name, where=s.why))
            found.add(s.cost("flash"), s.cost("ram"))
    elif by == "file":
        files = SourceFiles(image.path)
        for s in image.symbols:
            name = files.of(s)
            groups.setdefault((name,), Group(name)).add(s.cost("flash"), s.cost("ram"))
    else:
        for name, size, s in link_map.owners(image):
            name = archive_of(name) if by == "archive" else name
            groups.setdefault((name,), Group(name)).add(size * s.flash, size * s.ram)
    return groups


def _symbol_groups(image: Image, link_map: LinkMap | None) -> dict[tuple, Group]:
    # A clone of a global function is a local symbol; keep it with its global parent.
    global_names = {base_name(s.name) for s in image.symbols if not s.is_local}
    objects = _object_lookup(image, link_map) if link_map else lambda symbol: symbol.file
    groups: dict[tuple, Group] = {}
    for s in image.symbols:
        base = base_name(s.name)
        is_static = s.is_local and not (base != s.name and base in global_names)
        found = groups.setdefault((base, s.file if is_static else None), Group(base))
        found.add(s.cost("flash"), s.cost("ram"))
        found.where = found.where or objects(s)
        found.members.append(s.name)
        found.aliases += s.aliases
    return groups


def _object_lookup(image: Image, link_map: LinkMap):
    spans = {}
    for output, address, size, object_file in link_map.inputs:
        if size:
            spans.setdefault(output, []).append((address, address + size, object_file))

    def lookup(symbol):
        for start, end, object_file in spans.get(symbol.section.name, ()):
            if start <= symbol.address < end:
                return object_file
        return symbol.file

    return lookup


def match_groups(old: dict[tuple, Group], new: dict[tuple, Group], by: str):
    """Pairs (old group or None, new group or None) that describe the same thing."""
    old, new = dict(old), dict(new)
    pairs = [(old.pop(key), new.pop(key)) for key in list(old) if key in new]

    def pair_up(identities):
        """Match what is left when an identity occurs exactly once on each side."""
        old_ids, new_ids = _unique(old, identities), _unique(new, identities)
        for identity in sorted(old_ids.keys() & new_ids.keys()):
            old_key, new_key = old_ids[identity], new_ids[identity]
            if old_key in old and new_key in new:  # not matched by another alias already
                pairs.append((old.pop(old_key), new.pop(new_key)))

    if by == "symbol":
        # The file was renamed, or the symbol became static or global.
        pair_up(lambda g: {g.name})
        # Another alias of the same function now represents it.
        pair_up(lambda g: {g.name, *g.aliases})
    elif by in ("file", "object"):
        # The build directory moved: compare the last parts of the path.
        for parts in (3, 2, 1):
            pair_up(lambda g, n=parts: {"/".join(g.name.split("/")[-n:])})

    return pairs + [(g, None) for g in old.values()] + [(None, g) for g in new.values()]


def _unique(groups: dict[tuple, Group], identities) -> dict[str, tuple]:
    seen = Counter(i for g in groups.values() for i in identities(g))
    return {i: key for key, g in groups.items() for i in identities(g) if seen[i] == 1}
