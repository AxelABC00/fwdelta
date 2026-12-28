"""The reports: every table adds up, and nothing that matters is left out silently."""

import re
from pathlib import Path

import pytest

from fwdelta.elf import FirmwareError, Image, Section, Symbol, load_image, parse_region
from fwdelta.report import check_report, diff_report, size_report, to_markdown, to_text
from fwdelta.sources import LinkMap

FIXTURES = Path(__file__).parent / "fixtures"
GROUPINGS = ["symbol", "file", "section", "object", "archive"]


def image(name, **options):
    return load_image(FIXTURES / f"{name}.elf", **options)


def link_map(name, by):
    return LinkMap(FIXTURES / f"{name}.map") if by in ("object", "archive") else None


def table(text, header):
    """The (flash, ram) numbers of the lines below the header, as a reader would add them up."""
    lines = text.split(header, 1)[1].splitlines()[1:]
    found = [re.match(r"[| ]*([+-]?[\d,]+)[| ]+([+-]?[\d,]+) ", line) for line in lines]
    return [tuple(int(m[i].replace(",", "")) for i in (1, 2)) for m in found if m]


def assert_adds_up(report):
    for memory in ("flash", "ram"):
        parts = [row[memory] for row in report["rows"]]
        parts += [report["more"][memory], report["unattributed"][memory]]
        assert sum(parts) == report["total"][memory]
    for text in (to_text(report), to_markdown(report)):
        *parts, total = table(text, f" {report['by']}")
        assert tuple(map(sum, zip(*parts))) == total == tuple(report["total"].values())


@pytest.mark.parametrize("by", GROUPINGS)
@pytest.mark.parametrize("limit", [0, 1, 3, 1000])
@pytest.mark.parametrize("chain", ["gcc", "zig"])
def test_tables_add_up_to_the_totals(chain, by, limit):
    old, new = f"{chain}-v1", f"{chain}-v2"
    size = size_report(image(new), by, limit, link_map=link_map(new, by))
    assert_adds_up(size)
    assert size["unattributed"]["flash"] >= 0 and size["unattributed"]["ram"] >= 0

    diff = diff_report(image(old), image(new), by, limit,
                       old_map=link_map(old, by), new_map=link_map(new, by))  # fmt: skip
    assert_adds_up(diff)
    for report in (size, diff):
        everything = report["more"]["count"] + len(report["rows"])
        assert len(report["rows"]) == (min(limit, everything) if limit else everything)


def test_totals_are_the_ones_the_linker_printed():
    usage = [dict(re.findall(r"(\w+):\s+(\d+) B", (FIXTURES / f"gcc-{v}.usage").read_text()))
             for v in ("v1", "v2")]  # fmt: skip
    report = diff_report(image("gcc-v1"), image("gcc-v2"))
    for side, printed in zip(("old", "new"), usage):
        assert report[side]["flash"] == int(printed["FLASH"])
        assert report[side]["ram"] == int(printed["RAM"])


def test_diff_says_what_happened_to_each_symbol():
    added = diff_report(image("gcc-v1"), image("gcc-v2"))
    rows = {(r["name"], r["where"]): r for r in added["rows"]}
    assert rows["buffer", "log.c"]["ram"] == 512 - 128
    assert rows["buffer", "log.c"]["change"] == "changed"
    assert ("buffer", "main.c") not in rows  # same size in both
    back = diff_report(image("gcc-v2"), image("gcc-v1"))
    names = [{r["name"] for r in report["rows"] if r["change"] == change}
             for report, change in ((added, "added"), (back, "removed"))]  # fmt: skip
    assert names[0] == names[1] != set()


def test_an_image_does_not_differ_from_itself():
    report = diff_report(image("gcc-v1"), image("gcc-v1"))
    assert report["rows"] == [] and report["total"] == {"flash": 0, "ram": 0}


@pytest.mark.parametrize("sort", ["flash", "ram"])
def test_sort(sort):
    sizes = [r[sort] for r in size_report(image("gcc-v2"), sort=sort)["rows"]]
    assert sizes == sorted(sizes, reverse=True) and sizes[0] > sizes[-1]


def firmware(*sections, symbols=()):
    return Image(Path("x.elf"), list(sections), list(symbols))


def ram(name, size):
    return Section(name, 0x20000000, size, flash=False, ram=True, why="")


def test_growth_hidden_by_a_heap_that_fills_the_ram_is_pointed_out():
    old = firmware(ram(".bss", 100), ram(".heap", 900))
    new = firmware(ram(".bss", 160), ram(".heap", 840))
    (note,) = [n for n in diff_report(old, new)["notes"] if "RAM total is the same" in n]
    assert ".bss +60, .heap -60" in note
    for quiet in (old, firmware(ram(".bss", 160), ram(".heap", 900))):
        assert not any("RAM total" in n for n in diff_report(old, quiet)["notes"])


def test_missing_symbols_and_debug_information_are_pointed_out():
    stripped = firmware(ram(".bss", 100))
    report = size_report(stripped)
    assert "no symbol table" in report["notes"][0]
    assert report["unattributed"]["ram"] == 100
    without_debug = Symbol("a", 0x20000000, 80, stripped.sections[0], False, None)
    report = size_report(firmware(ram(".bss", 100), symbols=[without_debug]), "file")
    assert "-g" in " ".join(report["notes"])
    assert size_report(image("gcc-v1"), "file")["notes"] == []


def test_flash_and_ram_of_other_processors_are_called_a_guess(tmp_path):
    data = bytearray((FIXTURES / "gcc-v1.elf").read_bytes())
    data[18:20] = (243).to_bytes(2, "little")  # e_machine: EM_RISCV
    path = tmp_path / "riscv.elf"
    path.write_bytes(data)
    assert "not an Arm image" in " ".join(size_report(load_image(path))["notes"])
    corrected = load_image(path, regions=[parse_region("ram=0x20000000+16K")])
    assert size_report(corrected)["notes"] == size_report(image("gcc-v1"))["notes"] == []


def test_names_cannot_break_the_terminal_or_the_table():
    section = ram(".bss", 100)
    names = ["\x1b[31mred\nline", "a|b`c", "n" * 500]
    symbols = [Symbol(n, 0x20000000, 10, section, False, None) for n in names]
    report = size_report(firmware(section, symbols=symbols))
    assert "\x1b" not in to_text(report) and "?[31mred?line" in to_text(report)
    assert r"`a\|b'c`" in to_markdown(report)
    assert max(map(len, to_text(report).splitlines())) < 150
    assert "n" * 500 in {r["name"] for r in report["rows"]}


def test_check_budgets_at_the_exact_limit():
    new = image("gcc-v2")
    flash, used_ram = new.total("flash"), new.total("ram")
    assert check_report(new, {"flash": flash, "ram": used_ram})["ok"]
    report = check_report(new, {"flash": flash - 1, "ram": used_ram})
    assert not report["ok"] and [c["ok"] for c in report["checks"]] == [False, True]
    assert "1 too many" in to_text(report) and "OVER" in to_markdown(report)


def test_check_growth_counts_for_each_memory():
    old, new = image("gcc-v1"), image("gcc-v2")
    growth = {m: new.total(m) - old.total(m) for m in ("flash", "ram")}
    assert growth["flash"] > growth["ram"] > 0
    report = check_report(new, {}, old, max_growth=growth["ram"])
    assert {c["memory"]: c["ok"] for c in report["checks"]} == {"flash": False, "ram": True}
    assert check_report(new, {}, old, max_growth=growth["flash"])["ok"]
    assert check_report(old, {}, new, max_growth=0)["ok"]  # it became smaller
    assert report["details"]["total"] == growth


def test_check_without_anything_to_check_is_an_error():
    with pytest.raises(FirmwareError, match="nothing to check"):
        check_report(image("gcc-v1"), {})
    with pytest.raises(FirmwareError, match="base"):
        check_report(image("gcc-v1"), {}, max_growth=10)
