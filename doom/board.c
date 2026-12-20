/* SPDX-License-Identifier: GPL-2.0-or-later */
/* PICASO S1 F407, SSD1309 and shared HC165. No motion/heater/FRAM I/O. */
#include "board.h"
#define R(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define RCC 0x40023800u
#define FLASH 0x40023c00u
#define GPIOB 0x40020400u
#define GPIOC 0x40020800u
#define GPIOD 0x40020c00u
#define UART5 0x40005000u
#define IWDG 0x40003000u
#define DWT_CYCCNT R(0xe0001004u)
static uint32_t last_cycle, ms, remainder, next_scan;
static int lcd_busy;
static uint8_t last_ab, button;
static int8_t quadrature, turn;
static uint32_t button_since;
static uint16_t pulse;
static int long_sent;

static void watchdog(void) { R(IWDG)=0xaaaau; }
static void gpio_mode(uint32_t b,unsigned p,unsigned mode) {
    R(b)=(R(b)&~(3u<<(2*p)))|(mode<<(2*p));
    R(b+4)&=~(1u<<p);
    R(b+8)=(R(b+8)&~(3u<<(2*p)))|(2u<<(2*p));
    R(b+12)&=~(3u<<(2*p));
}
static void out(uint32_t b,unsigned p,unsigned v) {
    R(b+0x18)=v ? 1u<<p : 1u<<(16+p);
}
static void af(uint32_t b,unsigned p,unsigned val) {
    uint32_t a=b+0x20+4*(p/8);unsigned shift=(p%8)*4;
    R(a)=(R(a)&~(15u<<shift))|(val<<shift);
    gpio_mode(b,p,2);
}
static void delay_cycles(uint32_t n) {
    uint32_t t=DWT_CYCCNT;while((uint32_t)(DWT_CYCCNT-t)<n) {}
}
static void delay_half(void) { delay_cycles(90); }
static void lcd_byte(unsigned data,uint8_t v) {
    out(GPIOD,5,1);out(GPIOB,3,0);out(GPIOD,7,data);out(GPIOD,5,0);
    for(unsigned i=0;i<8;i++) {
        out(GPIOB,5,v&0x80);delay_half();out(GPIOB,3,1);delay_half();
        out(GPIOB,3,0);v<<=1;
    }
    out(GPIOD,5,1);out(GPIOD,7,1);
}
static uint8_t hc165(void) {
    out(GPIOD,5,1);out(GPIOB,3,0);out(GPIOD,7,0);delay_half();
    out(GPIOD,7,1);delay_half();
    uint8_t v=0;
    for(unsigned i=0;i<8;i++) {
        v=(v<<1)|((R(GPIOB+0x10)>>4)&1u);
        out(GPIOB,3,1);delay_half();out(GPIOB,3,0);delay_half();
    }
    return v;
}
uint32_t board_ms(void) {
    uint32_t now=DWT_CYCCNT, delta=now-last_cycle;last_cycle=now;
    ms+=delta/168000u;remainder+=delta%168000u;
    if(remainder>=168000u) {ms++;remainder-=168000u;}
    return ms;
}
void board_service(void) {
    watchdog();
    uint32_t now=board_ms();
    if(lcd_busy || (int32_t)(now-next_scan)<0) return;
    next_scan=now+1;
    uint8_t r=hc165(),ab=r&3u, b=!(r&4u);
    static const int8_t q[16]={0,-1,1,0,1,0,0,-1,-1,0,0,1,0,1,-1,0};
    quadrature+=q[(last_ab<<2)|ab];last_ab=ab;
    if(quadrature>=2) {if(turn<8)turn++;quadrature=0;}
    if(quadrature<=-2) {if(turn>-8)turn--;quadrature=0;}
    if(b!=button && (uint32_t)(now-button_since)>15) {
        if(b) {button_since=now;long_sent=0;}
        else {if(!long_sent)pulse|=1u;button_since=now;}
        button=b;
    }
    if(button && !long_sent && now-button_since>=700) {
        pulse|=1u<<8;long_sent=1;
    }
}
uint16_t board_keys(void) {
    board_service();
    uint16_t k=pulse;pulse=0;
    if(turn>0){k|=1u<<7;turn--;}
    if(turn<0){k|=1u<<6;turn++;}
    return k;
}
void uart_put(uint8_t v) {
    while(!(R(UART5)&(1u<<7)))board_service();
    R(UART5+4)=v;
}
int uart_get(uint32_t timeout) {
    uint32_t start=board_ms();
    do {
        uint32_t sr=R(UART5);
        if(sr&0x0fu) { (void)R(UART5+4); return -1; }
        if(sr&(1u<<5))return R(UART5+4)&255u;
        board_service();
    }while(board_ms()-start<timeout);
    return -1;
}
void oled_draw(const uint8_t *frame) {
    for(unsigned p=0;p<8;p++) {
        lcd_busy=1;
        lcd_byte(0,0xb0u|p);lcd_byte(0,0x10);lcd_byte(0,0);
        for(unsigned x=0;x<128;x++) {
            lcd_byte(1,frame[p*128+x]);
            if((x&15u)==15u){lcd_busy=0;board_service();lcd_busy=1;}
        }
        lcd_busy=0;board_service();
    }
}
/* Diagnostic: outlined rectangle, stylized DOOM lettering, bottom bars=code. */
void board_banner(unsigned code) {
    static uint8_t f[1024];
    static const uint8_t font[3][5]={{0x7f,0x41,0x41,0x22,0x1c},{0x3e,0x41,0x41,0x41,0x3e},{0x7f,2,4,2,0x7f}};
    for(unsigned i=0;i<1024;i++)f[i]=0;
    for(unsigned x=0;x<128;x++){f[x]=1;f[896+x]=128;}
    for(unsigned p=0;p<8;p++){f[p*128]=255;f[p*128+127]=255;}
    for(unsigned i=0;i<4;i++)for(unsigned x=0;x<5;x++)for(unsigned y=0;y<7;y++)
        if(font[i==0?0:i==3?2:1][x]&(1u<<y))
            for(unsigned a=0;a<3;a++)for(unsigned b=0;b<3;b++){
                unsigned px=25+i*21+x*3+a,py=17+y*3+b;
                f[(py/8)*128+px]|=1u<<(py%8);
            }
    for(unsigned i=0;i<code && i<12;i++)
        for(unsigned x=0;x<6;x++)f[6*128+8+i*9+x]=0x7e;
    oled_draw(f);
}
void board_init(void) {
    /* HSI -> PLL 168 MHz, independent of inherited clock configuration.
       No external crystal or USB required for this UART prototype. */
    R(0xe000e010u)=0; R(0xe000ed04u)=(1u<<25)|(1u<<27);
    for(unsigned i=0;i<8;i++){R(0xe000e180u+4*i)=0xffffffffu;R(0xe000e280u+4*i)=0xffffffffu;}
    R(0xe000ed08u)=0x08010000u;
    R(RCC)|=1u;while(!(R(RCC)&2u))watchdog();
    R(RCC+8)&=~3u;while(R(RCC+8)&12u)watchdog();
    R(RCC)&=~(1u<<24);while(R(RCC)&(1u<<25))watchdog();
    R(RCC+0x40)|=1u<<28; (void)R(RCC+0x40);
    R(0x40007000u)|=1u<<14;
    R(FLASH)=0x705u;
    R(RCC+8)=(R(RCC+8)&~(0xfu<<4|7u<<10|7u<<13))|(5u<<10)|(4u<<13);
    R(RCC+4)=16u|(336u<<6)|(7u<<24);
    R(RCC)|=1u<<24;while(!(R(RCC)&(1u<<25)))watchdog();
    R(RCC+8)=(R(RCC+8)&~3u)|2u;while((R(RCC+8)&12u)!=8u)watchdog();
    R(0xe000edfcu)|=1u<<24;R(0xe0001000u)|=1u;DWT_CYCCNT=0;
    last_cycle=0;
    R(RCC+0x30)|=(1u<<1)|(1u<<2)|(1u<<3);(void)R(RCC+0x30);
    R(RCC+0x40)|=1u<<20;(void)R(RCC+0x40);
    R(RCC+0x20)|=1u<<20;R(RCC+0x20)&=~(1u<<20);
    af(GPIOC,12,8);af(GPIOD,2,8);
    R(UART5+0x0c)=0;R(UART5+0x10)=0;R(UART5+0x14)=0;
    R(UART5+8)=168u; /* APB1 42 MHz / 250000 */
    R(UART5+0x0c)=(1u<<13)|(1u<<3)|(1u<<2);
    out(GPIOD,5,1);out(GPIOD,6,0);out(GPIOD,7,1);
    out(GPIOB,3,0);out(GPIOB,5,0);
    gpio_mode(GPIOD,5,1);gpio_mode(GPIOD,6,1);gpio_mode(GPIOD,7,1);
    gpio_mode(GPIOB,3,1);gpio_mode(GPIOB,5,1);gpio_mode(GPIOB,4,0);
    delay_cycles(3360000u);out(GPIOD,6,1);delay_cycles(3360000u);watchdog();
    const uint8_t init[]={0xae,0xd5,0x80,0xa8,0x3f,0xd3,0,0x40,0x8d,0x14,0x20,2,0xa1,0xc8,0xda,0x12,0x81,239,0xd9,0xa1,0xdb,0,0x2e,0xa4,0xa6,0xaf};
    for(unsigned i=0;i<sizeof(init);i++)lcd_byte(0,init[i]);
    last_ab=hc165()&3u;button_since=board_ms();
}
