"""Read an ELF file and decide which bytes cost flash, which cost RAM, and which symbol owns them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile

SHF_WRITE, SHF_ALLOC = 0x1, 0x2
INIT_ARRAYS = {"SHT_INIT_ARRAY", "SHT_FINI_ARRAY", "SHT_PREINIT_ARRAY"}
MEMORIES = ("flash", "ram")


class FirmwareError(Exception):
    """The input cannot be used; the message is meant for the user."""


@dataclass(frozen=True)
class Region:
    """An address range that the user says is flash or RAM."""

    kind: str
    start: int
    size: int

    def __contains__(self, address: int) -> bool:
        return self.start <= address < self.start + self.size


@dataclass(frozen=True)
class Section:
    name: str
    address: int
    size: int
    flash: bool
    ram: bool
    why: str

    def cost(self, memory: str) -> int:
        return self.size if getattr(self, memory) else 0


@dataclass(frozen=True)
class Symbol:
    """A symbol and the bytes it owns. No byte is owned by two symbols."""

    name: str
    address: int
    size: int
    section: Section
    is_local: bool
    file: str | None  # the STT_FILE entry in front of a local symbol
    aliases: tuple[str, ...] = ()

    def cost(self, memory: str) -> int:
        return self.size if getattr(self.section, memory) else 0


@dataclass(frozen=True)
class Image:
    path: Path
    sections: list[Section]
    symbols: list[Symbol]
    ignored: list[str] = field(default_factory=list)
    unsure: bool = False  # not Arm, and the user gave no regions: flash/RAM may be told apart wrong

    def total(self, memory: str) -> int:
        return sum(section.cost(memory) for section in self.sections)


def parse_size(text: str) -> int:
    """'256K' -> 262144. K and M are 1024-based; decimal and 0x numbers are accepted."""
    match = re.fullmatch(r"(0x[0-9a-f]+|\d+)([km]?)(?:i?b)?", text.strip().lower())
    if not match:
        raise ValueError(f"not a size: {text!r} (examples: 256K, 1M, 4096, 0x1000)")
    return int(match[1], 0) * {"": 1, "k": 1024, "m": 1024 * 1024}[match[2]]


def parse_region(text: str) -> Region:
    """'ram=0x20000000+64K' -> Region('ram', 0x20000000, 65536)."""
    match = re.fullmatch(r"(flash|ram)=(\w+)\+(\w+)", text.strip().lower())
    if not match:
        raise ValueError(f"not a region: {text!r} (example: ram=0x20000000+64K)")
    return Region(match[1], parse_size(match[2]), parse_size(match[3]))


def load_image(path: Path, regions: list[Region] = (), ignore: list[str] = ()) -> Image:
    """Parse one ELF file. `ignore` holds names of sections to leave out of every number."""
    try:
        with open(path, "rb") as stream:
            elf = ELFFile(stream)
            if elf["e_type"] not in ("ET_EXEC", "ET_DYN"):
                raise FirmwareError(f"{path}: not a linked firmware image ({elf['e_type']})")
            sections = _read_sections(elf, regions)
            ignored = [s.name for s in sections.values() if s.name in ignore]
            sections = {i: s for i, s in sections.items() if s.name not in ignore}
            symbols = _read_symbols(elf, sections)
            unsure = elf["e_machine"] != "EM_ARM" and not regions
    except OSError as error:
        raise FirmwareError(f"{path}: {error.strerror}") from error
    except FirmwareError:
        raise
    except ELFError as error:
        raise FirmwareError(f"{path}: not a readable ELF file ({error})") from error
    except Exception as error:  # damaged files make pyelftools raise many different types
        raise FirmwareError(f"{path}: damaged ELF file ({type(error).__name__})") from error
    return Image(Path(path), list(sections.values()), symbols, ignored, unsure)


def _read_sections(elf: ELFFile, regions: list[Region]) -> dict[int, Section]:
    segments = [s.header for s in elf.iter_segments("PT_LOAD") if s["p_filesz"]]
    if all(s["p_paddr"] == 0 for s in segments):
        segments = []  # this linker did not fill in load addresses

    found = []
    for index, section in enumerate(elf.iter_sections()):
        header = section.header
        if not header["sh_flags"] & SHF_ALLOC or not header["sh_size"]:
            continue
        load_address = header["sh_addr"]
        if header["sh_type"] != "SHT_NOBITS":
            for s in segments:
                offset = header["sh_offset"] - s["p_offset"]
                if 0 <= offset and offset + header["sh_size"] <= s["p_filesz"]:
                    load_address = s["p_paddr"] + offset
                    break
        found.append((index, section.name, header, load_address))

    is_arm = elf["e_machine"] == "EM_ARM"
    has_copies = any(load != header["sh_addr"] for _, _, header, load in found)
    sections = {}
    for index, name, header, load_address in found:
        flash, ram, why = classify(header, load_address, regions, is_arm, has_copies)
        sections[index] = Section(name, header["sh_addr"], header["sh_size"], flash, ram, why)
    return sections


def classify(header, load_address, regions, is_arm, has_copies) -> tuple[bool, bool, str]:
    """Return (costs flash, costs RAM, reason). This is the whole flash/RAM decision."""
    address = header["sh_addr"]
    has_contents = header["sh_type"] != "SHT_NOBITS"

    for region in regions:
        if address in region:
            if region.kind == "flash":
                return True, False, "in a flash region you gave"
            return has_contents, True, "in a RAM region you gave"

    if not has_contents:
        return False, True, "no contents in the file"
    if load_address != address:
        return True, True, f"copied at start-up from {load_address:#010x}"
    if is_arm and 0x20000000 <= address < 0x40000000:
        return True, True, "in the Cortex-M SRAM address range"
    if header["sh_flags"] & SHF_WRITE and header["sh_type"] not in INIT_ARRAYS and not has_copies:
        return True, True, "writable, and the file has no separate load addresses"
    return True, False, "used in place"


def _read_symbols(elf: ELFFile, sections: dict[int, Section]) -> list[Symbol]:
    table = elf.get_section_by_name(".symtab")
    if table is None:
        return []
    is_arm = elf["e_machine"] == "EM_ARM"
    tls_start = min((s["p_vaddr"] for s in elf.iter_segments("PT_TLS")), default=0)

    candidates: dict[int, list] = {index: [] for index in sections}
    file = None
    for symbol in table.iter_symbols():
        kind, binding = symbol["st_info"]["type"], symbol["st_info"]["bind"]
        if kind == "STT_FILE":
            file = symbol.name or None
            continue
        section = sections.get(symbol["st_shndx"])
        if section is None or not symbol["st_size"] or kind == "STT_SECTION":
            continue
        address = symbol["st_value"]
        if kind == "STT_TLS":
            address += tls_start  # TLS symbols hold an offset, not an address
        elif is_arm and kind == "STT_FUNC":
            address &= ~1  # bit 0 only says "this is Thumb code"
        is_local = binding == "STB_LOCAL"
        # Which name represents a group of aliases: typed before untyped, global, weak, local.
        rank = (kind == "STT_NOTYPE", {"STB_GLOBAL": 0, "STB_WEAK": 1}.get(binding, 2))
        end = min(address + symbol["st_size"], section.address + section.size)
        candidates[symbol["st_shndx"]].append(
            (address, end, (rank, symbol.name), is_local, file if is_local else None)
        )

    symbols = []
    for index, found in candidates.items():
        found.sort(key=lambda c: (c[0], -c[1], c[2]))
        spans = [(start, end) for start, end, *_ in found]
        aliases: dict[tuple[int, int], list[str]] = {}
        for start, end, (_, name), *_ in found:
            aliases.setdefault((start, end), []).append(name)
        for (start, end, (_, name), is_local, source), owned in zip(found, owned_bytes(spans)):
            if owned:
                others = tuple(aliases[start, end][1:])
                symbols.append(
                    Symbol(name, start, owned, sections[index], is_local, source, others)
                )
    return symbols


def owned_bytes(spans: list[tuple[int, int]]) -> list[int]:
    """For spans sorted by (start, -end): how many bytes each adds that no earlier one covers."""
    covered = 0
    owned = []
    for start, end in spans:
        owned.append(max(0, end - max(start, covered)))
        covered = max(covered, end)
    return owned
