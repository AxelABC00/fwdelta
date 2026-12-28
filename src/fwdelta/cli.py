"""The command line: size, diff, check and mcp."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .compare import GROUPINGS
from .elf import FirmwareError, Image, load_image, parse_region, parse_size
from .report import SORTS, check_report, diff_report, size_report, to_markdown, to_text
from .sources import LinkMap

OK, OVER_BUDGET, BAD_INPUT = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except FirmwareError as error:
        print(f"fwdelta: {error}", file=sys.stderr)
        return BAD_INPUT


def load(paths: list[Path], regions, ignore: list[str]) -> list[Image]:
    """Load images; a section to ignore that is in none of them is an error, not a silent no-op."""
    images = [load_image(path, regions, ignore) for path in paths]
    for name in ignore:
        if not any(name in image.ignored for image in images):
            known = ", ".join(section.name for section in images[-1].sections)
            raise FirmwareError(f"no section named {name} to ignore (there are: {known})")
    return images


def _size(args) -> int:
    (image,) = load([args.elf], args.region, args.ignore_section)
    link_map = LinkMap(args.map) if args.map else None
    return _print(args, size_report(image, args.by, args.limit, args.sort, link_map))


def _diff(args) -> int:
    old, new = load([args.old, args.new], args.region, args.ignore_section)
    maps = [LinkMap(path) for path in args.map or ()] or [None, None]
    return _print(args, diff_report(old, new, args.by, args.limit, args.sort, *maps))


def _check(args) -> int:
    paths = [args.base, args.elf] if args.base else [args.elf]
    *base, new = load(paths, args.region, args.ignore_section)
    budgets = {m: getattr(args, m) for m in ("flash", "ram") if getattr(args, m) is not None}
    report = check_report(
        new, budgets, base[0] if base else None, args.max_growth, args.by, args.limit
    )
    _print(args, report)
    return OK if report["ok"] else OVER_BUDGET


def _mcp(args) -> int:
    try:
        from .mcp_server import serve
    except ModuleNotFoundError as error:
        raise FirmwareError(
            f"the MCP server needs Python 3.11+ and the extra 'fwdelta[mcp]' ({error})"
        ) from error
    serve(args.root)
    return OK


def _print(args, report: dict) -> int:
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(to_markdown(report) if args.format == "markdown" else to_text(report))
    return OK


def _argument(parse):
    """Let argparse show the message of our own ValueError."""

    def convert(text):
        try:
            return parse(text)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error

    return convert


def _count(text: str) -> int:
    if not text.isdecimal():
        raise ValueError(f"not a number of rows: {text!r}")
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fwdelta", description="What uses flash and RAM in a firmware ELF, and what grew."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    common = argparse.ArgumentParser(add_help=False)
    output = common.add_mutually_exclusive_group()
    output.add_argument("--json", dest="format", action="store_const", const="json")
    output.add_argument("--markdown", dest="format", action="store_const", const="markdown")
    common.add_argument("--limit", type=_argument(_count), default=15, metavar="N",
                        help="rows to show, 0 for all (default: 15)")  # fmt: skip
    common.add_argument("--region", type=_argument(parse_region), action="append", default=[],
                        metavar="KIND=START+SIZE",
                        help="say what an address range is, e.g. ram=0x20000000+64K")  # fmt: skip
    common.add_argument("--ignore-section", action="append", default=[], metavar="NAME",
                        help="leave a section out, e.g. a .heap that fills the RAM")  # fmt: skip
    sort = argparse.ArgumentParser(add_help=False)
    sort.add_argument("--sort", choices=SORTS, default="largest",
                      help="order of the rows (default: the larger of flash and RAM)")  # fmt: skip

    size = commands.add_parser("size", parents=[common, sort], help="what uses the memory")
    size.add_argument("elf", type=Path)
    size.add_argument("--by", choices=GROUPINGS, default="symbol")
    size.add_argument("--map", type=Path, help="linker map file, for --by object or archive")
    size.set_defaults(run=_size)

    diff = commands.add_parser("diff", parents=[common, sort], help="what changed between builds")
    diff.add_argument("old", type=Path)
    diff.add_argument("new", type=Path)
    diff.add_argument("--by", choices=GROUPINGS, default="symbol")
    diff.add_argument("--map", type=Path, nargs=2, metavar=("OLD_MAP", "NEW_MAP"),
                      help="linker map files, for --by object or archive")  # fmt: skip
    diff.set_defaults(run=_diff)

    check = commands.add_parser("check", parents=[common], help="exit with 1 when over budget")
    check.add_argument("elf", type=Path)
    size_argument = _argument(parse_size)
    check.add_argument("--flash", type=size_argument, metavar="SIZE", help="budget, e.g. 256K")
    check.add_argument("--ram", type=size_argument, metavar="SIZE", help="budget, e.g. 64K")
    check.add_argument("--base", type=Path, metavar="OLD_ELF", help="build to compare with")
    check.add_argument("--max-growth", type=size_argument, metavar="SIZE",
                       help="allowed growth since --base, for flash and for RAM")  # fmt: skip
    check.add_argument("--by", choices=("symbol", "file", "section"), default="symbol")
    check.set_defaults(run=_check)

    mcp = commands.add_parser("mcp", help="run the MCP server on stdin/stdout")
    mcp.add_argument("--root", type=Path, required=True, metavar="DIR",
                     help="the only directory the server may read from")  # fmt: skip
    mcp.set_defaults(run=_mcp)
    return parser


if __name__ == "__main__":
    sys.exit(main())
