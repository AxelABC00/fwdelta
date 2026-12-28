"""How many characters an agent reads: one firmware_diff answer, or `nm` of both files.

    python scripts/characters.py OLD.elf NEW.elf [NM]

Needs the mcp extra, and an nm that reads the firmware (default: arm-none-eabi-nm).
"""

import asyncio
import subprocess
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters


async def ask(old: Path, new: Path) -> str:
    server = StdioServerParameters(
        command=sys.executable, args=["-m", "fwdelta.cli", "mcp", "--root", str(old.anchor)]
    )
    async with Client(server) as client:
        files = {"old_elf": str(old), "new_elf": str(new)}
        result = await client.call_tool("firmware_diff", files)
        assert not result.is_error, result.content[0].text
        return result.content[0].text


old, new = (Path(name).resolve() for name in sys.argv[1:3])
nm = sys.argv[3] if len(sys.argv) > 3 else "arm-none-eabi-nm"
listing = "".join(
    subprocess.run(
        [nm, "-S", "--size-sort", path], capture_output=True, text=True, check=True
    ).stdout
    for path in (old, new)
)
print(f"nm of both files: {len(listing):>9,} characters")
print(f"firmware_diff:    {len(asyncio.run(ask(old, new))):>9,} characters")
