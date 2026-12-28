/* A made-up Cortex-M4 part: 64K flash, 16K RAM. */
ENTRY(reset_handler)
MEMORY
{
  FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = 64K
  RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 16K
}
SECTIONS
{
  .isr_vector : { KEEP(*(.isr_vector)) } > FLASH
  .text       : { *(.text .text.*) } > FLASH
  .rodata     : { *(.rodata .rodata.*) . = ALIGN(4); } > FLASH
  .ARM.exidx  : { *(.ARM.exidx .ARM.exidx.*) } > FLASH
  .init_array : { KEEP(*(.init_array .init_array.*)) } > FLASH

  /* Code that runs from RAM: it needs flash for its load image as well. */
  .ramfunc    : { *(.ramfunc .ramfunc.*) . = ALIGN(4); } > RAM AT> FLASH
  .data       : { data_start = .; *(.data .data.*) . = ALIGN(4); data_end = .; } > RAM AT> FLASH
  .bss (NOLOAD) : { bss_start = .; *(.bss .bss.* COMMON) . = ALIGN(4); bss_end = .; } > RAM
  /* Reserved space: no symbol covers it, so it must show up as unattributed. */
  .stack (NOLOAD) : { . = ALIGN(8); . += 0x400; stack_top = .; } > RAM

  data_load = LOADADDR(.ramfunc);
}
