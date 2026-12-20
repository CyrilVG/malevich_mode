/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef BOARD_H
#define BOARD_H
#include <stdint.h>
void board_init(void);
uint32_t board_ms(void);
void board_service(void);
void uart_put(uint8_t v);
int uart_get(uint32_t timeout_ms);
void oled_draw(const uint8_t *frame);
uint16_t board_keys(void);
void board_banner(unsigned code);
#endif
