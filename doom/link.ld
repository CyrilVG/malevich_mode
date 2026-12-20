/* SPDX-License-Identifier: GPL-2.0-or-later */
ENTRY(Reset_Handler)
MEMORY {
 FLASH (rx) : ORIGIN = 0x08010000, LENGTH = 448K
 RAM (rwx)  : ORIGIN = 0x20000000, LENGTH = 128K
 CCM (rw)   : ORIGIN = 0x10000000, LENGTH = 64K
}
_stack_top = ORIGIN(RAM) + LENGTH(RAM);
SECTIONS {
 .isr_vector : { KEEP(*(.isr_vector)) } > FLASH
 .text : { *(.text*) *(.rodata*) . = ALIGN(4); } > FLASH
 .ARM.extab : { *(.ARM.extab*) } > FLASH
 .ARM.exidx : { *(.ARM.exidx*) } > FLASH
 .data : { . = ALIGN(4); _sdata = .; *(.data*) . = ALIGN(4); _edata = .; } > RAM AT > FLASH
 _sidata = LOADADDR(.data);
 .bss (NOLOAD) : { . = ALIGN(4); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(4); _ebss = .; } > RAM
 .ccm (NOLOAD) : { . = ALIGN(4); *(.ccm*) . = ALIGN(4); } > CCM
 /DISCARD/ : { *(.note*) *(.comment*) }
}
ASSERT(_ebss <= _stack_top - 8192, "Less than 8 KiB stack reserve")
