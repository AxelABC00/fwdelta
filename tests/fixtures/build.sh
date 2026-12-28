#!/usr/bin/env bash
# Rebuilds the ELF and map fixtures from src/. The tests do not need this: the results are committed.
#
#   CROSS=/path/to/arm-none-eabi- ./build.sh
#
# Needs uvx (it fetches zig = clang + lld from PyPI) and an Arm GNU toolchain; nothing is installed.
# The *.size files hold what GNU `size -A` printed, and gcc-*.usage what GNU ld itself reported.
set -euo pipefail
cd "$(dirname "$0")"
: "${CROSS:=arm-none-eabi-}"
out=$PWD
work=$(mktemp -d)
cp src/* "$work"
cd "$work"

flags=(-O2 -g1 -ffreestanding -ffunction-sections -fdata-sections "-ffile-prefix-map=$work=.")
zig() { uvx --from ziglang==0.17.1 python -m ziglang "$@"; }
zig_target=(-target thumb-freestanding-eabi -mcpu=cortex_m4)
gcc_target=(-mcpu=cortex-m4 -mthumb)

for version in v1 v2; do
  define=()
  [ $version = v2 ] && define=(-DV2)
  for toolchain in gcc zig; do
    if [ $toolchain = gcc ]; then
      cc=("${CROSS}gcc" "${gcc_target[@]}") cxx=("${CROSS}g++" "${gcc_target[@]}") ar=("${CROSS}ar")
      extra=()
    else
      cc=(zig cc "${zig_target[@]}") cxx=(zig c++ "${zig_target[@]}") ar=(zig ar)
      extra=(-fno-sanitize=all -fdebug-compilation-dir=.)
    fi
    for source in startup main log crc; do
      "${cc[@]}" "${flags[@]}" ${extra[@]+"${extra[@]}"} ${define[@]+"${define[@]}"} -c $source.c -o $source.o
    done
    "${cxx[@]}" "${flags[@]}" ${extra[@]+"${extra[@]}"} ${define[@]+"${define[@]}"} \
      -fno-exceptions -fno-rtti -c filter.cpp -o filter.o
    rm -f libutil.a
    "${ar[@]}" rcs libutil.a crc.o
    name=$toolchain-$version
    objects=(startup.o main.o log.o filter.o libutil.a)
    if [ $toolchain = gcc ]; then
      "${cc[@]}" -nostdlib -Wl,--gc-sections "-Wl,-Map=$name.map" -T link.ld \
        "${objects[@]}" -lgcc -Wl,--print-memory-usage -o $name.elf > "$out/$name.usage"
    else
      zig ld.lld --gc-sections -z max-page-size=16 "-Map=$name.map" -T link.ld "${objects[@]}" -o $name.elf
    fi
    "${CROSS}size" -A $name.elf > "$out/$name.size"
    # Keep the name of a library in the map, drop the directory it was found in.
    sed -E 's#(^|[ (])/[^ ()]*/#\1#g' $name.map > "$out/$name.map"
    cp $name.elf "$out/"
  done
done
echo "built in $work"
