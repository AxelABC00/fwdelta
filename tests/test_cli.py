"""The command line: exit codes, output formats and errors a user can act on."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from fwdelta.cli import main

FIXTURES = Path(__file__).parent / "fixtures"
V1, V2 = str(FIXTURES / "gcc-v1.elf"), str(FIXTURES / "gcc-v2.elf")
MAP1, MAP2 = str(FIXTURES / "gcc-v1.map"), str(FIXTURES / "gcc-v2.map")


@pytest.fixture
def run(capsys):
    def call(*args):
        try:
            code = main([str(a) for a in args])
        except SystemExit as stop:  # argparse
            code = stop.code
        return code, *capsys.readouterr()

    return call


@pytest.mark.parametrize(
    "args, code",
    [
        (["size", V1], 0),
        (["diff", V1, V2], 0),
        (["check", V2, "--flash", "1M", "--ram", "64K"], 0),
        (["check", V2, "--flash", "1K"], 1),
        (["check", V2, "--ram", "1K"], 1),
        (["check", V2, "--base", V1, "--max-growth", "1M"], 0),
        (["check", V2, "--base", V1, "--max-growth", "0"], 1),
        (["check", V2, "--flash", "1M", "--base", V1], 0),
        (["check", V2], 2),
        (["check", V2, "--max-growth", "1K"], 2),
        (["check", V2, "--flash", "lots"], 2),
        (["size", V2, "--by", "archive"], 2),
        (["size", V2, "--region", "rom=0+1K"], 2),
        (["size", V2, "--limit", "-1"], 2),
        (["size", V2, "--ignore-section", ".hepa"], 2),
        (["size", __file__], 2),
        (["diff", V1, "missing.elf"], 2),
        ([], 2),
    ],
)
def test_exit_codes(run, args, code):
    got, out, err = run(*args)
    assert got == code
    assert bool(err) == (code == 2) and bool(out) == (code != 2)
    assert "Traceback" not in err


@pytest.mark.parametrize(
    "args, message",
    [
        (["size", __file__], "not a readable ELF file"),
        (["size", "missing.elf"], "missing.elf: No such file or directory"),
        (["size", V1, "--ignore-section", ".hepa"], "no section named .hepa"),
        (["size", V1, "--by", "object"], "-Wl,-Map="),
        (["check", V1, "--flash", "1.5K"], "examples: 256K"),
    ],
)
def test_error_messages(run, args, message):
    assert message in run(*args)[2]


def test_size_by_archive_with_map(run):
    code, out, _ = run("size", V2, "--by", "archive", "--map", MAP2)
    assert code == 0 and "libutil.a" in out


def test_diff_by_object_takes_two_maps(run):
    code, out, _ = run("diff", V1, V2, "--by", "object", "--map", MAP1, MAP2, "--json")
    rows = {r["name"]: r for r in json.loads(out)["rows"]}
    assert code == 0 and rows["log.o"]["ram"] == 512 - 128


def test_json(run):
    report = json.loads(run("diff", V1, V2, "--json", "--limit", 0)[1])
    assert report["total"]["ram"] == report["new"]["ram"] - report["old"]["ram"]
    assert report["more"] == {"count": 0, "flash": 0, "ram": 0}
    checked = json.loads(run("check", V2, "--flash", "1K", "--json")[1])
    assert checked["ok"] is False and checked["checks"][0]["allowed"] == 1024


def test_markdown_is_a_table(run):
    out = run("check", V2, "--flash", "1K", "--base", V1, "--markdown")[1]
    assert "| OVER | flash total |" in out and "| flash | ram | symbol | |" in out


def test_region_and_ignored_section_change_the_totals(run):
    def ram(*options):
        return json.loads(run("size", V1, "--json", *options)[1])["total"]["ram"]

    assert ram("--ignore-section", ".stack") == ram() - 1024
    assert ram("--region", "flash=0x20000000+16K") == 0


def test_section_rows_say_why(run):
    assert "copied at start-up from 0x" in run("size", V1, "--by", "section")[1]


def test_installed_command():
    command = Path(sys.executable).parent / "fwdelta"
    done = subprocess.run([command, "check", V2, "--flash", "1K"], capture_output=True, text=True)
    assert done.returncode == 1 and done.stdout.startswith("OVER  flash total")
