"""Where bytes come from, and matching the symbols of two builds."""

from pathlib import Path

import pytest

from fwdelta.compare import Group, base_name, group, match_groups
from fwdelta.elf import FirmwareError, Image, Section, Symbol, load_image
from fwdelta.sources import LinkMap

FIXTURES = Path(__file__).parent / "fixtures"


def groups(name, by, with_map=False):
    link_map = LinkMap(FIXTURES / f"{name}.map") if with_map else None
    return group(load_image(FIXTURES / f"{name}.elf"), by, link_map)


def changes(old, new, by="symbol"):
    """{name: flash growth} for everything that changed."""
    result = {}
    for a, b in match_groups(old, new, by):
        delta = (b.flash if b else 0) - (a.flash if a else 0)
        if delta:
            result[(b or a).name] = delta
    return result


@pytest.mark.parametrize(
    "name, base",
    [
        ("scale.constprop.0", "scale"),
        ("f.isra.0.constprop.1", "f"),
        ("f.part.0.cold", "f"),
        ("buffer.1234", "buffer"),
        ("main", "main"),
        (".str.1", ".str"),
        ("driver.partition", "driver.partition"),
        ("_ZN4core3fmt5write17h0123456789abcdefE", "_ZN4core3fmt5writeE"),
    ],
)
def test_base_name(name, base):
    assert base_name(name) == base


def test_specialised_function_is_matched_with_its_plain_version():
    old, new = groups("gcc-v1", "symbol"), groups("gcc-v2", "symbol")
    assert old["scale", "main.c"].members == ["scale.constprop.0"]
    assert new["scale", "main.c"].members == ["scale"]
    assert changes(old, new)["scale"] == 52 - 40


def test_static_symbols_with_one_name_stay_apart():
    old, new = groups("gcc-v1", "symbol"), groups("gcc-v2", "symbol")
    pairs = {b.where: b.ram - a.ram for a, b in match_groups(old, new, "symbol")
             if a and b and b.name == "buffer"}  # fmt: skip
    assert pairs == {"main.c": 0, "log.c": 512 - 128}


def test_changes_add_up_to_the_growth_of_the_totals():
    for by, with_map in [("symbol", False), ("file", False), ("section", False),
                         ("object", True), ("archive", True)]:  # fmt: skip
        for chain in ("gcc", "zig"):
            old, new = (load_image(FIXTURES / f"{chain}-{v}.elf") for v in ("v1", "v2"))
            a, b = groups(f"{chain}-v1", by, with_map), groups(f"{chain}-v2", by, with_map)
            for img, found in ((old, a), (new, b)):
                claimed = sum(g.flash for g in found.values())
                assert 0.5 * img.total("flash") < claimed <= img.total("flash")
            growth = sum(g.flash for g in b.values()) - sum(g.flash for g in a.values())
            assert sum(changes(a, b, by).values()) == growth


def test_clone_of_a_global_function_belongs_to_it():
    text = Section(".text", 0, 200, flash=True, ram=False, why="")

    def build(*symbols):
        found = [
            Symbol(n, 0, size, text, local, "a.c" if local else None) for n, size, local in symbols
        ]
        return group(Image(Path("x"), [text], found), "symbol")

    old = build(("f", 100, False))
    new = build(("f", 40, False), ("f.part.0", 70, True))
    assert changes(old, new) == {"f": 10}


def test_renamed_file_and_alias_are_not_removed_plus_added():
    old = {("f", "a.c"): Group("f", 10), ("uart", None): Group("uart", 4, aliases=["spi", "i2c"])}
    new = {("f", "b.c"): Group("f", 12), ("spi", None): Group("spi", 4, aliases=["uart", "i2c"])}
    assert changes(old, new) == {"f": 2}


def test_moved_build_directory_still_matches_files():
    old = {("/a/target/cortexm.c",): Group("/a/target/cortexm.c", 100)}
    new = {("src/target/cortexm.c",): Group("src/target/cortexm.c", 90)}
    assert changes(old, new, "file") == {"src/target/cortexm.c": -10}


def test_source_files_come_from_debug_information():
    found = {name: g.flash for (name,), g in groups("gcc-v2", "file").items()}
    assert found["crc.c"] == 56 + 8  # crc32 and the veneer the linker put behind it
    assert found["main.c"] > 1024  # holds the font table, a global without STT_FILE entry


@pytest.mark.parametrize("chain", ["gcc", "zig"])
def test_archives_come_from_the_map(chain):
    found = {name: g.flash for (name,), g in groups(f"{chain}-v2", "archive", True).items()}
    crc = groups(f"{chain}-v2", "symbol")["crc32", None].flash
    assert crc <= found["libutil.a"] <= crc + 24
    assert "libutil.a(crc.o)" in {g.name for g in groups(f"{chain}-v2", "object", True).values()}


def test_map_is_required_and_must_belong_to_the_image():
    with pytest.raises(FirmwareError, match="map"):
        groups("gcc-v1", "archive")
    with pytest.raises(FirmwareError, match="not a GNU ld or lld map"):
        LinkMap(FIXTURES / "gcc-v1.size")


def test_debug_sections_in_a_map_do_not_claim_code_at_address_zero(tmp_path):
    path = tmp_path / "zero.map"
    path.write_text(
        "\nLinker script and memory map\n\n"
        ".text           0x00000000       0x20\n"
        " .text.main     0x00000000       0x20 main.o\n\n"
        ".debug_info     0x00000000      0x100\n"
        " .debug_info    0x00000000      0x100 a_debug.o\n"
    )
    text = Section(".text", 0, 0x20, flash=True, ram=False, why="")
    found = group(Image(Path("x"), [text], []), "object", LinkMap(path))
    assert {g.name: g.flash for g in found.values()} == {"main.o": 0x20}
