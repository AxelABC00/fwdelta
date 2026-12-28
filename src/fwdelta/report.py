"""Turn images into plain dicts (the --json output), and the dicts into text or Markdown.

In every report: the rows + "more" + "unattributed" = "total", for flash and for RAM.
"""

from __future__ import annotations

from .compare import Group, group, match_groups
from .demangle import demangle
from .elf import MEMORIES, FirmwareError, Image
from .sources import NO_FILE, LinkMap

SORTS = ("largest", *MEMORIES)
NAME_WIDTH = 120  # longer names (C++ templates) are cut in text and Markdown, not in the JSON


def size_report(
    image: Image, by: str = "symbol", limit: int = 0, sort: str = "largest",
    link_map: LinkMap | None = None,
) -> dict:  # fmt: skip
    """What uses the memory of one image. A limit of 0 keeps every row."""
    groups = group(image, by, link_map).values()
    rows = [_row(g, g.flash, g.ram) for g in groups]
    total = {memory: image.total(memory) for memory in MEMORIES}
    report = {"file": str(image.path), "by": by}
    return report | _table(rows, total, limit, sort) | _remarks([image], by, groups)


def diff_report(
    old: Image, new: Image, by: str = "symbol", limit: int = 0, sort: str = "largest",
    old_map: LinkMap | None = None, new_map: LinkMap | None = None,
) -> dict:  # fmt: skip
    """What changed from one image to the other. Every number except "old" and "new" is a change."""
    old_groups, new_groups = group(old, by, old_map), group(new, by, new_map)
    rows = []
    for a, b in match_groups(old_groups, new_groups, by):
        before, after = a or Group(""), b or Group("")
        row = _row(b or a, after.flash - before.flash, after.ram - before.ram)
        if row["flash"] or row["ram"]:
            row["change"] = "changed" if a and b else "added" if b else "removed"
            rows.append(row)
    sides = {
        name: {"file": str(image.path)} | {memory: image.total(memory) for memory in MEMORIES}
        for name, image in (("old", old), ("new", new))
    }
    total = {memory: sides["new"][memory] - sides["old"][memory] for memory in MEMORIES}
    remarks = _remarks([old, new], by, new_groups.values())
    remarks["notes"] += _hidden_growth(old, new)
    return sides | {"by": by} | _table(rows, total, limit, sort) | remarks


def check_report(
    new: Image, budgets: dict[str, int], base: Image | None = None, max_growth: int | None = None,
    by: str = "symbol", limit: int = 0,
) -> dict:  # fmt: skip
    """Compare totals with budgets ({"flash": 262144}) and growth since `base` with `max_growth`."""
    if not budgets and max_growth is None:
        raise FirmwareError("nothing to check: give a flash or RAM budget, or a maximum growth")
    if max_growth is not None and base is None:
        raise FirmwareError("a maximum growth needs a base image to compare with")
    checks = [_check(memory, "total", new.total(memory), budgets[memory]) for memory in budgets]
    if max_growth is not None:
        for memory in MEMORIES:
            growth = new.total(memory) - base.total(memory)
            checks.append(_check(memory, "growth", growth, max_growth))
    details = diff_report(base, new, by, limit) if base else size_report(new, by, limit)
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "details": details}


def _check(memory: str, what: str, bytes_: int, allowed: int) -> dict:
    return {"memory": memory, "what": what, "bytes": bytes_, "allowed": allowed,
            "ok": bytes_ <= allowed}  # fmt: skip


def _row(g: Group, flash: int, ram: int) -> dict:
    return {"name": g.name, "where": g.where, "flash": flash, "ram": ram}


def _table(rows: list[dict], total: dict, limit: int, sort: str) -> dict:
    def weight(row):
        sizes = abs(row["flash"]), abs(row["ram"])
        return max(sizes) if sort == "largest" else sizes[MEMORIES.index(sort)]

    rows = sorted(rows, key=lambda r: (-weight(r), r["name"], r["where"] or ""))
    shown, hidden = (rows[:limit], rows[limit:]) if limit else (rows, [])
    readable = demangle(row["name"] for row in shown)
    for row in shown:
        row["name"] = _printable(readable[row["name"]])
        row["where"] = row["where"] and _printable(row["where"])
    return {
        "total": total,
        "rows": shown,
        "more": {"count": len(hidden)} | {m: sum(r[m] for r in hidden) for m in MEMORIES},
        "unattributed": {m: total[m] - sum(r[m] for r in rows) for m in MEMORIES},
    }


def _remarks(images: list[Image], by: str, groups) -> dict:
    notes = [f"{i.path} has no symbol table (stripped?)" for i in images if not i.symbols]
    if any(i.unsure for i in images):
        notes.append("this is not an Arm image, so the split into flash and RAM may be wrong; look "
                     "at it by section and correct it with regions")  # fmt: skip
    unknown = sum(g.flash + g.ram for g in groups if g.name == NO_FILE)
    if by == "file" and unknown * 2 > sum(g.flash + g.ram for g in groups):
        notes.append("most symbols have no source file; was the firmware built with -g?")
    return {"ignored_sections": sorted({n for i in images for n in i.ignored}), "notes": notes}


def _hidden_growth(old: Image, new: Image) -> list[str]:
    """Some linker scripts give all RAM that is left to one section; then the total never moves."""
    if old.total("ram") != new.total("ram"):
        return []
    change: dict[str, int] = {}
    for image, sign in ((old, -1), (new, 1)):
        for section in image.sections:
            change[section.name] = change.get(section.name, 0) + sign * section.cost("ram")
    moved = ", ".join(f"{name} {n:+,}" for name, n in change.items() if n)
    if not moved:
        return []
    return [f"the RAM total is the same but its sections are not ({moved}); if one of them fills "
            "the RAM that is left, ignore that section to see the real change"]  # fmt: skip


def _printable(name: str) -> str:
    """Names come from the file: no control characters may reach a terminal."""
    return "".join(c if c.isprintable() else "?" for c in name)


def _number(n: int, signed: bool) -> str:
    return f"{n:+,}" if signed and n else f"{n:,}"


def _lines(report: dict) -> list[tuple[int, int, str, str, str]]:
    """The table that text and Markdown share: (flash, RAM, change, name, where)."""

    def cut(text):
        return text if len(text) <= NAME_WIDTH else text[: NAME_WIDTH - 3] + "..."

    lines = [(r["flash"], r["ram"], r.get("change", ""), cut(r["name"]), cut(r["where"] or ""))
             for r in report["rows"]]  # fmt: skip
    more, rest, total = report["more"], report["unattributed"], report["total"]
    if more["count"]:
        lines.append((more["flash"], more["ram"], "", f"({more['count']:,} more)", ""))
    if rest["flash"] or rest["ram"]:
        lines.append((rest["flash"], rest["ram"], "", f"(in no {report['by']})", ""))
    lines.append((total["flash"], total["ram"], "", "total", ""))
    return lines


def _footnotes(report: dict) -> list[str]:
    ignored = report["ignored_sections"]
    return ([f"ignored: {', '.join(ignored)}"] if ignored else []) + [
        f"note: {note}" for note in report["notes"]
    ]


def _verdict(check: dict) -> tuple[str, str, str]:
    """('OVER', 'flash total', '53,108 of 52,000 bytes, 1,108 too many')."""
    signed = check["what"] == "growth"
    text = f"{_number(check['bytes'], signed)} of {_number(check['allowed'], signed)} bytes"
    if not check["ok"]:
        text += f", {check['bytes'] - check['allowed']:,} too many"
    return "ok" if check["ok"] else "OVER", f"{check['memory']} {check['what']}", text


def to_text(report: dict) -> str:
    if "checks" in report:
        verdicts = [_verdict(check) for check in report["checks"]]
        lines = [f"{status:<5} {what:<13} {text}" for status, what, text in verdicts]
        return "\n".join([*lines, "", to_text(report["details"])])

    is_diff = "old" in report
    out = []
    if is_diff:
        out.append(f"{'':5} {'old':>10} {'new':>10} {'change':>9}")
        for memory in MEMORIES:
            old, new = report["old"][memory], report["new"][memory]
            out.append(f"{memory:5} {old:>10,} {new:>10,} {_number(new - old, True):>9}")
        out.append("")
    out.append(f"{'flash':>9} {'ram':>9}  {report['by']}")
    for flash, ram, change, name, where in _lines(report):
        numbers = f"{_number(flash, is_diff):>9} {_number(ram, is_diff):>9}"
        label = f"{change:<8}{name}" if is_diff else name
        out.append(f"{numbers}  {label}" + (f"  [{where}]" if where else ""))
    return "\n".join(out + _footnotes(report))


def to_markdown(report: dict) -> str:
    if "checks" in report:
        out = ["| | budget | result |", "|---|---|---|"]
        out += [f"| {status} | {what} | {text} |"
                for status, what, text in map(_verdict, report["checks"])]  # fmt: skip
        return "\n".join([*out, "", to_markdown(report["details"])])

    def code(text):
        return "`" + text.replace("`", "'").replace("|", "\\|") + "`"

    is_diff = "old" in report
    out = []
    if is_diff:
        out += ["| | old | new | change |", "|---|--:|--:|--:|"]
        for memory in MEMORIES:
            old, new = report["old"][memory], report["new"][memory]
            out.append(f"| {memory} | {old:,} | {new:,} | {_number(new - old, True)} |")
        out.append("")
    out += [f"| flash | ram | {report['by']} | |", "|--:|--:|---|---|"]
    rows = len(report["rows"])
    for position, (flash, ram, change, name, where) in enumerate(_lines(report)):
        label = code(name) if position < rows else name
        remark = " ".join(filter(None, [change, code(where) if where else ""]))
        out.append(f"| {_number(flash, is_diff)} | {_number(ram, is_diff)} | {label} | {remark} |")
    notes = [f"\n{note}" for note in _footnotes(report)]
    return "\n".join(out + notes)
