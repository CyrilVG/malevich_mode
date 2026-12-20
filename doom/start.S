/* SPDX-License-Identifier: GPL-2.0-or-later */
.syntax unified
.cpu cortex-m4
.thumb
.section .isr_vector,"a",%progbits
.word _stack_top
.word Reset_Handler
.word Fault_Handler
.word Fault_Handler
.word Fault_Handler
.word Fault_Handler
.word Fault_Handler
.word 0,0,0,0
.word Fault_Handler
.word Fault_Handler
.word 0
.word Fault_Handler
.word Fault_Handler
.rept 82
.word Fault_Handler
.endr
.section .text.Reset_Handler,"ax",%progbits
.thumb_func
.global Reset_Handler
Reset_Handler:
 cpsid i
 ldr r0, =_stack_top
 msr msp, r0
 movs r0, #0
 msr control, r0
 msr basepri, r0
 msr faultmask, r0
 isb
 ldr r0, =0xe000ed08
 ldr r1, =0x08010000
 str r1, [r0]
 dsb
 isb
 ldr r0, =_sidata
 ldr r1, =_sdata
 ldr r2, =_edata
1: cmp r1,r2
 bhs 2f
 ldr r3,[r0],#4
 str r3,[r1],#4
 b 1b
2: ldr r1, =_sbss
 ldr r2, =_ebss
 movs r3,#0
3: cmp r1,r2
 bhs 4f
 str r3,[r1],#4
 b 3b
4: bl main
 b Fault_Handler
.thumb_func
Fault_Handler:
 cpsid i
 b .
