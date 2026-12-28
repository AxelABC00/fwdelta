"""Flash and RAM totals, checked against numbers that GNU size and GNU ld printed."""

import re
from pathlib import Path

import pytest

from fwdelta.elf import (
    FirmwareError, classify, load_image, owned_bytes, parse_region, parse_size,
)  # fmt: skip

FIXTURES = Path(__file__).parent / "fixtures"
NAMES = ["gcc-v1", "gcc-v2", "zig-v1", "zig-v2"]


def image(name, **options):
    return load_image(FIXTURES / f"{name}.elf", **options)


def symbol(img, name):
    return next(s for s in img.symbols if s.name == name)


@pytest.mark.parametrize("name", NAMES)
def test_sections_equal_gnu_size(name):
    listed = {}
    for line in (FIXTURES / f"{name}.size").read_text().splitlines():
        match = re.match(r"(\.\S+)\s+(\d+)\s+(\d+)$", line)
        if match and int(match[3]):  # sections at address 0 are debug information here
            listed[match[1]] = int(match[2])
    assert {s.name: s.size for s in image(name).sections} == listed


@pytest.mark.parametrize("name", ["gcc-v1", "gcc-v2"])
def test_totals_equal_what_the_linker_reported(name):
    usage = (FIXTURES / f"{name}.usage").read_text()
    used = {m[1]: int(m[2]) for m in re.finditer(r"(\w+):\s+(\d+) B", usage)}
    img = image(name)
    assert {"FLASH": img.total("flash"), "RAM": img.total("ram")} == used


@pytest.mark.parametrize("name", NAMES)
def test_section_kinds(name):
    kinds = {s.name: (s.flash, s.ram) for s in image(name).sections}
    assert kinds[".text"] == kinds[".rodata"] == (True, False)
    assert kinds[".data"] == kinds[".ramfunc"] == (True, True)
    assert kinds[".bss"] == kinds[".stack"] == (False, True)
    assert not any(name.startswith(".debug") for name in kinds)


@pytest.mark.parametrize("name", NAMES)
def test_symbols_never_own_a_byte_twice(name):
    img = image(name)
    for section in img.sections:
        spans = sorted((s.address, s.address + s.size) for s in img.symbols if s.section == section)
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
        assert sum(b - a for a, b in spans) <= section.size
        assert all(section.address <= a and b <= section.address + section.size for a, b in spans)


def test_aliases_are_one_symbol():
    img = image("gcc-v1")
    names = [s.name for s in img.symbols]
    assert "uart_handler" not in names and "spi_handler" not in names
    assert symbol(img, "default_handler").aliases == ("spi_handler", "uart_handler")


def test_thumb_bit_is_removed():
    assert symbol(image("gcc-v1"), "default_handler").address == 0x08000020


def test_owned_bytes_with_nested_and_overlapping_spans():
    assert owned_bytes([(0, 10), (0, 10), (2, 5), (8, 14), (20, 21)]) == [10, 0, 0, 4, 1]


def test_region_overrides_the_default():
    img = image("gcc-v1", regions=[parse_region("ram=0x08000000+64K")])
    assert img.total("ram") == image("gcc-v1").total("ram") + 580 - 16  # GNU size: text 580, of which
    # .ramfunc (16) was in RAM before
    img = image("gcc-v1", regions=[parse_region("flash=0x20000000+16K")])
    assert img.total("ram") == 0


def test_ignored_section_leaves_every_number():
    img = image("gcc-v1", ignore=[".stack"])
    assert img.total("ram") == image("gcc-v1").total("ram") - 1024
    assert img.ignored == [".stack"]


@pytest.mark.parametrize(
    "address, load, flags, kind, is_arm, has_copies, expected",
    [
        (0x400D0000, 0x400D0000, 0x3, "SHT_PROGBITS", False, False, (True, True)),  # ESP32 .data
        (0x08001000, 0x08001000, 0x3, "SHT_INIT_ARRAY", True, False, (True, False)),
        (0x08001000, 0x08001000, 0x3, "SHT_PROGBITS", True, True, (True, False)),
        (0x24000000, 0x24000000, 0x2, "SHT_PROGBITS", True, True, (True, True)),  # AXI SRAM
        (0x24000000, 0x24000000, 0x2, "SHT_PROGBITS", False, True, (True, False)),
    ],
)
def test_default_rule(address, load, flags, kind, is_arm, has_copies, expected):
    header = {"sh_addr": address, "sh_type": kind, "sh_flags": flags}
    assert classify(header, load, [], is_arm, has_copies)[:2] == expected


def test_sizes():
    assert [parse_size(t) for t in ("256K", "1M", "4096", "0x1000", "2KiB")] == [
        262144, 1048576, 4096, 4096, 2048,
    ]  # fmt: skip
    for bad in ("", "-1", "1.5K", "12G"):
        with pytest.raises(ValueError):
            parse_size(bad)


def test_unusable_files_give_a_clear_error(tmp_path):
    text = tmp_path / "a.elf"
    text.write_text("not an ELF file")
    cut = tmp_path / "b.elf"
    cut.write_bytes((FIXTURES / "gcc-v1.elf").read_bytes()[:3000])
    for path in (text, cut, tmp_path / "missing.elf", tmp_path):
        with pytest.raises(FirmwareError):
            load_image(path)
