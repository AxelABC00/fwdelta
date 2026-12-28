# fwdelta

Your firmware grew and no longer fits. What did it?

`fwdelta` reads one or two linked ELF files and tells how much flash and RAM they use, what uses it,
what changed between two builds, and whether the result is over budget. It is a command line tool, a
CI check, and an MCP server for coding agents. It needs no toolchain and no map file.

## Quick start

Two releases of the Raspberry Pi [debugprobe](https://github.com/raspberrypi/debugprobe) firmware:

```sh
url=https://github.com/raspberrypi/debugprobe/releases/download
curl -L -o debugprobe-2.3.0.elf $url/debugprobe-v2.3.0/debugprobe.elf
curl -L -o debugprobe-2.3.1.elf $url/debugprobe-v2.3.1/debugprobe.elf
uvx --from git+https://github.com/AxelABC00/fwdelta fwdelta diff debugprobe-2.3.0.elf debugprobe-2.3.1.elf
```

```
             old        new    change
flash     52,676     53,108      +432
ram      154,988    155,420      +432

    flash       ram  symbol
     +352      +352  added   vTaskDelete
      +88       +88  added   tud_unmount_cb
      +70       +70  changed dap_edpt_reset
      -68       -68  changed dap_edpt_open
      -24       -24  changed dap_edpt_deinit
      +20       +20  changed usb_thread
       -4        -4  changed dap_edpt_xfer_cb
       -2        -2          (in no symbol)
     +432      +432          total
```

The release pulled in FreeRTOS's `vTaskDelete`. It costs RAM too, because this firmware copies its
code to RAM at start-up. The rows always add up to the total: what does not fit in the table is in
an `(N more)` row, and bytes without a symbol (string literals, padding, some assembly) are in
`(in no symbol)`.

The commands below are written as `fwdelta ...`; put the same `uvx --from ...` in front, or install
it with `uv tool install git+https://github.com/AxelABC00/fwdelta`. Python 3.10 or newer.

## Commands

```sh
fwdelta size a.elf                          # totals and the largest symbols
fwdelta diff old.elf new.elf                # what grew
fwdelta check new.elf --flash 256K --ram 64K --base old.elf --max-growth 1K
fwdelta mcp --root DIR                      # MCP server on stdin/stdout
```

- `--by symbol|file|section`, and `object` or `archive` for `size` and `diff` with the linker's map
  file (`--map`). `file` needs debug information.
- `--limit N` rows (0 = all); `--sort flash|ram` for `size` and `diff`.
- `--json` or `--markdown`.
- `--ignore-section NAME` leaves a section out of every number.
- `--region ram=0x20000000+64K` corrects what counts as flash or RAM.
- Exit codes: 0 fine, 1 over budget, 2 wrong usage or unreadable file.

C++ and Rust names are made readable with `c++filt`, if there is one on the `PATH`.

### Growth that the RAM total hides

Some linker scripts give all RAM that is left to `.heap`. The RAM total then never changes. fwdelta
points this out; here for two Meshtastic releases (rak4631, 2.8.2 and 2.8.4):

```
$ fwdelta diff firmware-rak4631-2.8.2.d5f1619.elf firmware-rak4631-2.8.4.518d1da.elf --limit 3
             old        new    change
flash    717,568    747,128   +29,560
ram      243,712    243,712         0

    flash       ram  symbol
   +2,352         0  added   graphics::RadarRenderer::drawRadarOverlay(OLEDDisplay*, short, short)
   +1,976         0  added   TraceRouteModule::updateRoute(_meshtastic_MeshPacket&)
   -1,852         0  removed TraceRouteModule::alterReceivedProtobuf(_meshtastic_MeshPacket&, _meshtastic_RouteDiscovery*)
  +25,434      +558          (786 more)
   +1,650      -558          (in no symbol)
  +29,560         0          total
note: the RAM total is the same but its sections are not (.data +56, .bss +512, .heap -568); if one of them fills the RAM that is left, ignore that section to see the real change
```

With `--sort ram --ignore-section .heap` the RAM line becomes `96,600 97,168 +568`, and the first
row is `g_mirrorSlots`, +168.

## In CI

```
$ fwdelta check debugprobe-2.3.1.elf --flash 2M --ram 264K --base debugprobe-2.3.0.elf --max-growth 256 --limit 3
ok    flash total   53,108 of 2,097,152 bytes
ok    ram total     155,420 of 270,336 bytes
OVER  flash growth  +432 of +256 bytes, 176 too many
OVER  ram growth    +432 of +256 bytes, 176 too many
```

The table of `diff` follows (left out here), and the exit code is 1. `--max-growth` applies to flash
and to RAM separately. As steps of a GitHub Actions job, after your build:

```yaml
- uses: actions/setup-python@v7
  with:
    python-version: "3.13"
- run: pip install git+https://github.com/AxelABC00/fwdelta
- run: fwdelta check build/firmware.elf --flash 256K --ram 64K --markdown >> "$GITHUB_STEP_SUMMARY"
```

The last step fails when the firmware is over budget, and the table is on the summary page of the
run. To limit growth as well, download the ELF of your last release and add `--base` and
`--max-growth`.

## For coding agents (MCP)

```json
{
  "mcpServers": {
    "fwdelta": {
      "command": "uvx",
      "args": ["--from", "fwdelta[mcp] @ git+https://github.com/AxelABC00/fwdelta",
               "fwdelta", "mcp", "--root", "/path/to/your/project"]
    }
  }
}
```

Three read-only tools: `firmware_size`, `firmware_diff` and `firmware_check`. They answer with the
tables shown above, 15 rows by default and 100 at most. They read only files below `--root`; `..`
and symbolic links that lead out of it are refused. The server needs Python 3.11 or newer.

What an agent has to read, in characters (not tokens), for one `firmware_diff` with default options
and for `nm -S --size-sort` of both files:

| firmware | `nm` | `firmware_diff` |
|---|--:|--:|
| debugprobe 2.3.0, 2.3.1 | 56,397 | 524 |
| Black Magic Debug (native) 1.10.2, 2.0.0 | 99,293 | 1,050 |
| Meshtastic rak4631 2.8.2, 2.8.4 | 753,051 | 1,661 |

`python scripts/characters.py OLD.elf NEW.elf` measures this (from a clone, with the `mcp` extra and
`arm-none-eabi-nm`). An agent that writes its own script around `nm` can also keep the output short;
the table only compares with reading the listings.

## How it works

- **Flash or RAM** is decided per section. No contents in the file: RAM. Load address different from
  the run address, or an Arm address in the SRAM range: both. Everything else: flash.
  `fwdelta size a.elf --by section` prints the reason for each section.
- **Each byte is counted once.** Aliases such as default interrupt handlers are one symbol, and
  overlapping symbols do not count twice.
- **Symbols are matched by name** without compiler suffixes such as `.constprop.0`. Static symbols
  with the same name in different files stay apart. A symbol that became static, or whose file was
  renamed, is matched if the name is unique.

### Why `size` prints other numbers

For debugprobe 2.3.1, GNU `size` says text 57,204, data 0, bss 98,952. fwdelta says 53,108 bytes of
flash and 155,420 of RAM, from the same sections:

- `size` puts read-only sections under text even if they have no contents. Here that is 4,096 bytes
  of reserved space that is never written to flash.
- `size` does not know that the code (46,072 bytes) and the data (6,300) are copied to RAM and
  occupy it as well.

## When not to use it

- **ESP-IDF projects:** use `idf.py size` ([esp-idf-size](https://github.com/espressif/esp-idf-size)),
  which knows the memory map of the chip and also compares builds. On ESP32-C3 images the flash and
  symbol differences here looked plausible, but the RAM total was wrong until three dummy sections
  were ignored and the instruction RAM was given with `--region`.
- **Mach-O, PE or WebAssembly, or custom groupings:**
  [bloaty](https://github.com/google/bloaty) reads these, has more data sources and diffs too.
- **Stack use, call trees, or browsing by directory:**
  [puncover](https://github.com/HBehrens/puncover) shows them in a web page.
- **Crash addresses, disassembly, struct layout for agents:**
  [FwAnalyzer](https://github.com/wimi996123/FwAnalyzer), CLI and MCP.
- **Why something was placed at an address:**
  [linkmap-mcp](https://github.com/0xmortuex/linkmap-mcp) follows it through the map file and linker
  script. It also diffs builds over MCP; if that is all you need, look at it first.

## Limitations

- Tried on real release files for Cortex-M (RP2040, RP2350, nRF52840, STM32) and ESP32-C3 (RISC-V).
  On anything but Arm, fwdelta warns that the flash/RAM split may be wrong. Xtensa ESP32 was not
  tried. Nothing was run on hardware: these are static sizes, not stack or heap use at run time.
- Flash is the sum of the sections. Padding between sections is not counted, so an image can be
  slightly larger than the number here.
- A C++ function whose signature changed is shown as removed and added, as in the Meshtastic example.
- With LTO, symbols work but much of the code has no source file: `--by file` puts it under
  `<artificial>`.
- `--by file` is slow with much debug information: 17 s of CPU time for two ESP32-C3 files of 43 MB each.

## Tests

```sh
pip install -e ".[mcp,test]"
pytest
```

Totals are compared with what GNU `size` and GNU ld printed for small firmware built with GCC and
with clang/lld (`tests/fixtures/build.sh`). The MCP tests start the server and talk to it over stdio;
on Python 3.10 they are skipped.

MIT license.
