"""The same reports for coding agents, over the Model Context Protocol (stdio)."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .cli import load
from .elf import FirmwareError, Image, parse_region, parse_size
from .report import check_report, diff_report, size_report, to_text

MAX_ROWS = 100

By = Annotated[
    Literal["symbol", "file", "section"],
    Field(description="file needs debug info; section also says why it counts as flash or RAM"),
]
Limit = Annotated[int, Field(ge=1, le=MAX_ROWS, description="rows; the rest is summed up")]
Sort = Literal["largest", "flash", "ram"]
Ignore = Annotated[
    list[str], Field(description="sections to leave out, e.g. a .heap that fills the RAM left")
]
Regions = Annotated[
    list[str], Field(description="only if flash/RAM is guessed wrong: 'ram=0x20000000+64K'")
]
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def inside(root: Path, name: str) -> Path:
    """The real path of a file below root. Symlinks and '..' are resolved before the check."""
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ToolError(f"{name}: outside the directory this server may read ({root})")
    if not path.is_file():
        raise ToolError(f"{name}: no such file in {root}")
    return path


def build_server(root: Path) -> MCPServer:
    root = root.resolve()
    server = MCPServer(
        "fwdelta",
        version=__version__,
        log_level="WARNING",
        instructions="Flash and RAM use of firmware ELF files: totals, what uses them, what grew. "
        "Rows + 'more' + 'in no symbol' always add up to the total. All numbers are bytes.",
    )

    def images(names: list[str], regions: list[str], ignore: list[str]) -> list[Image]:
        return load([inside(root, n) for n in names], [parse_region(r) for r in regions], ignore)

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def firmware_size(
        elf: str, by: By = "symbol", limit: Limit = 15, sort: Sort = "largest",
        ignore_sections: Ignore = [], regions: Regions = [],
    ) -> str:  # fmt: skip
        """Flash and RAM totals of one firmware ELF file and its largest users."""
        with _errors_for_the_agent():
            (image,) = images([elf], regions, ignore_sections)
            return to_text(size_report(image, by, limit, sort))

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def firmware_diff(
        old_elf: str, new_elf: str, by: By = "symbol", limit: Limit = 15, sort: Sort = "largest",
        ignore_sections: Ignore = [], regions: Regions = [],
    ) -> str:  # fmt: skip
        """What grew, shrank, appeared or went away between two builds of a firmware."""
        with _errors_for_the_agent():
            old, new = images([old_elf, new_elf], regions, ignore_sections)
            return to_text(diff_report(old, new, by, limit, sort))

    @server.tool(annotations=READ_ONLY, structured_output=False)
    def firmware_check(
        elf: str,
        flash: Annotated[str | None, Field(description="flash budget, e.g. 256K")] = None,
        ram: Annotated[str | None, Field(description="RAM budget, e.g. 64K")] = None,
        base_elf: Annotated[str | None, Field(description="older build to compare with")] = None,
        max_growth: Annotated[
            str | None, Field(description="growth allowed since base_elf, per memory, e.g. 1K")
        ] = None,
        limit: Limit = 15, ignore_sections: Ignore = [], regions: Regions = [],
    ) -> str:  # fmt: skip
        """Does the firmware fit? One 'ok' or 'OVER' line per budget, then the largest users,
        or the largest changes if base_elf is given."""
        with _errors_for_the_agent():
            names = [base_elf, elf] if base_elf else [elf]
            *base, new = images(names, regions, ignore_sections)
            budgets = {m: parse_size(s) for m, s in (("flash", flash), ("ram", ram)) if s}
            growth = parse_size(max_growth) if max_growth else None
            return to_text(
                check_report(new, budgets, base[0] if base else None, growth, limit=limit)
            )

    return server


@contextmanager
def _errors_for_the_agent():
    """The SDK hides the text of other exceptions; ours are written to be read."""
    try:
        yield
    except (FirmwareError, ValueError) as error:
        raise ToolError(str(error)) from error


def serve(root: Path) -> None:
    if not root.is_dir():
        raise FirmwareError(f"{root}: not a directory")
    build_server(root).run("stdio")
