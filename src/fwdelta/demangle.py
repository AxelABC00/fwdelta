"""Readable C++ and Rust names, through the c++filt that comes with every binutils or LLVM."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterable


def demangle(names: Iterable[str]) -> dict[str, str]:
    """Map each name to a readable one; names stay as they are when c++filt is not there."""
    names = list(dict.fromkeys(names))
    result = {name: name for name in names}
    mangled = [name for name in names if name.startswith(("_Z", "_R"))]
    tool = shutil.which("c++filt") or shutil.which("arm-none-eabi-c++filt")
    if not mangled or not tool:
        return result
    try:
        run = subprocess.run(
            [tool, "--no-strip-underscore"],
            input="\n".join(mangled) + "\n",
            capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return result
    readable = run.stdout.splitlines()
    if run.returncode == 0 and len(readable) == len(mangled):
        result.update(zip(mangled, readable))
    return result
