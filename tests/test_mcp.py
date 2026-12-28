"""The MCP server, through a real client session over stdin/stdout."""

import asyncio
import os
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp.server.mcpserver", reason="needs Python 3.11+ and the mcp extra")
from mcp import Client, StdioServerParameters

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def root(tmp_path):
    """A readable directory with two builds, next to a file that must stay out of reach."""
    root = tmp_path / "project"
    (root / "build").mkdir(parents=True)
    shutil.copy(FIXTURES / "gcc-v1.elf", root / "old.elf")
    shutil.copy(FIXTURES / "gcc-v2.elf", root / "build" / "new.elf")
    shutil.copy(FIXTURES / "gcc-v1.elf", tmp_path / "secret.elf")
    (tmp_path / "project-2").mkdir()
    shutil.copy(FIXTURES / "gcc-v1.elf", tmp_path / "project-2" / "secret.elf")
    os.symlink(tmp_path / "secret.elf", root / "link.elf")
    os.symlink(tmp_path, root / "up")
    os.symlink(root / "old.elf", root / "good-link.elf")
    return root


def session(root, *calls):
    """Start the server, make the calls, return (tools, [(is_error, text), ...])."""

    async def talk():
        server = StdioServerParameters(
            command=sys.executable, args=["-m", "fwdelta.cli", "mcp", "--root", str(root)]
        )
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            results = [await client.call_tool(name, arguments) for name, arguments in calls]
            return tools, [(bool(r.is_error), r.content[0].text) for r in results]

    return asyncio.run(asyncio.wait_for(talk(), 30))


def test_tools_and_answers(root):
    tools, answers = session(
        root,
        ("firmware_size", {"elf": "old.elf", "by": "section"}),
        ("firmware_diff", {"old_elf": "old.elf", "new_elf": "build/new.elf", "limit": 2}),
        ("firmware_check", {"elf": "build/new.elf", "flash": "1K", "ram": "64K"}),
        ("firmware_check", {"elf": "build/new.elf", "base_elf": "old.elf", "max_growth": "1M"}),
        ("firmware_size", {"elf": "good-link.elf", "ignore_sections": [".stack"]}),
        ("firmware_size", {"elf": str(root / "old.elf"), "regions": ["flash=0x20000000+16K"]}),
    )
    assert {t.name for t in tools} == {"firmware_size", "firmware_diff", "firmware_check"}
    assert all(t.description and t.annotations.read_only_hint for t in tools)
    assert not any(is_error for is_error, _ in answers), answers
    size, diff, over, fits, ignored, region = (text for _, text in answers)
    assert "copied at start-up" in size
    assert "buffer  [log.c]" in diff and " more)" in diff and diff.count("\n") < 12
    assert over.startswith("OVER  flash total") and "ok    ram total" in over
    assert fits.startswith("ok    flash growth") and "OVER" not in fits
    assert "ignored: .stack" in ignored
    assert region.splitlines()[-1].split()[1:] == ["0", "total"]  # no RAM is left


def test_files_outside_the_root_are_refused(root):
    outside = ["../secret.elf", "build/../../secret.elf", "link.elf", "up/secret.elf",
               str(root.parent / "secret.elf"), "../project-2/secret.elf",
               "../does-not-exist.elf"]  # fmt: skip
    calls = [("firmware_size", {"elf": name}) for name in outside]
    calls.append(("firmware_diff", {"old_elf": "old.elf", "new_elf": "../secret.elf"}))
    calls.append(("firmware_check", {"elf": "old.elf", "ram": "1K", "base_elf": "link.elf"}))
    for is_error, text in session(root, *calls)[1]:
        assert is_error and "outside the directory" in text


def test_errors_tell_the_agent_what_to_do(root):
    (root / "notes.txt").write_text("hello")
    calls = [
        ("firmware_size", {"elf": "missing.elf"}, "no such file"),
        ("firmware_size", {"elf": "build"}, "no such file"),
        ("firmware_size", {"elf": "notes.txt"}, "not a readable ELF file"),
        ("firmware_size", {"elf": "old.elf", "limit": 5000}, "100"),
        ("firmware_size", {"elf": "old.elf", "regions": ["ram"]}, "example: ram="),
        ("firmware_check", {"elf": "old.elf"}, "nothing to check"),
        ("firmware_check", {"elf": "old.elf", "flash": "big"}, "examples: 256K"),
    ]
    answers = session(root, *[call[:2] for call in calls])[1]
    for (is_error, text), (_, _, expected) in zip(answers, calls):
        assert is_error and expected in text
