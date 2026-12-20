/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdint.h>
#include <string.h>
#include "board.h"
#include "i_platform.h"
#include "screen.h"
#define WAD_BASE 0x90000000u
#define WAD_LIMIT 0x91000000u
#define PAGE 512u
#define SLOTS 128u
static uint8_t cache[SLOTS][PAGE] __attribute__((section(".ccm"),aligned(4)));
static uint32_t tags[SLOTS];
static uint8_t valid[SLOTS], shade[256], oled[1024];
static uint8_t zone[64*1024] __attribute__((aligned(8)));
static uint32_t start_ms,last_keys_ms;
static uint16_t host_keys,old_keys;
static uint8_t rx[8+PAGE];
static uint16_t crc16(const uint8_t *p,unsigned n) {
    uint16_t c=0xffff;while(n--){c^=*p++;for(unsigned i=0;i<8;i++)c=(c>>1)^((c&1)?0xa001:0);}return c;
}
void I_Log(const char *s) {while(*s)uart_put((uint8_t)*s++);}
_Noreturn void I_Fatal(const char *s) {
    I_Log("\nFATAL: ");I_Log(s);I_Log("\n");board_banner(5);
    while(1)board_service();
}
_Noreturn void I_Quit(void) {I_Log("QUIT\n");board_banner(4);while(1)board_service();}
static int request(uint8_t op,uint32_t offset,uint8_t *dst) {
    uint8_t req[6]={0xa5,op,offset,offset>>8,offset>>16,offset>>24};
    unsigned n=op==1?PAGE:0;
    for(unsigned i=0;i<6;i++)uart_put(req[i]);
    uint32_t t=board_ms();
    int c;
    do {c=uart_get(100);if(board_ms()-t>2000)return 0;}while(c!=0x5a);
    for(unsigned i=0;i<8+n;i++){c=uart_get(100);if(c<0)return 0;rx[i]=c;}
    /* op, echoed offset[4], keys[2], status, data, CRC16 */
    c=uart_get(100);int hi=uart_get(100);
    if(c<0||hi<0||crc16(rx,8+n)!=(uint16_t)(c|(hi<<8)))return 0;
    if(rx[0]!=op||memcmp(rx+1,req+2,4)||rx[7])return 0;
    host_keys=rx[5]|(uint16_t)rx[6]<<8;
    if(n)memcpy(dst,rx+8,n);
    return 1;
}
void W_Fetch(const void *src,void *dst,uint16_t len) {
    uintptr_t a=(uintptr_t)src;
    if(a<WAD_BASE||a>=WAD_LIMIT){memcpy(dst,src,len);return;}
    uint32_t o=a-WAD_BASE;uint8_t *d=dst;
    if(o+len>WAD_LIMIT-WAD_BASE)I_Fatal("WAD address");
    while(len) {
        uint32_t p=o/PAGE,k=(p^(p>>7))&(SLOTS-1);
        unsigned i=o%PAGE,n=PAGE-i;if(n>len)n=len;
        if(!valid[k]||tags[k]!=p) {
            if(!request(1,p*PAGE,cache[k]))I_Fatal("WAD link lost");
            tags[k]=p;valid[k]=1;
        }
        memcpy(d,cache[k]+i,n);d+=n;o+=n;len-=n;
    }
}
uint8_t *I_ZoneBase(uint32_t *size){*size=sizeof(zone);return zone;}
int32_t I_GetTime(void){board_service();uint32_t t=board_ms()-start_ms;return (int32_t)((t/1000u)*35u+(t%1000u)*35u/1000u);}
void I_StartTic(void) {
    uint32_t t=board_ms();
    if(t-last_keys_ms>=50) {
        if(!request(2,0,0))I_Fatal("Input link lost");
        last_keys_ms=t;
    }
    uint16_t k=host_keys|board_keys(),changes=k^old_keys;
    for(unsigned i=0;i<12;i++)if(changes&(1u<<i)){
        event_t e={.type=(k&(1u<<i))?ev_keydown:ev_keyup,.data1=i};D_PostEvent(&e);
    }
    old_keys=k;
}
void DMX_PlaySound(const uint8_t *s,uint8_t v){(void)s;(void)v;}
void DMX_PlaySong(const uint8_t *s,boolean loop){(void)s;(void)loop;}
void I_SetPalette(const uint8_t *p) {
    uint8_t rgb[768];W_Fetch(p,rgb,sizeof(rgb));
    for(unsigned i=0;i<256;i++)shade[i]=(77u*rgb[i*3]+150u*rgb[i*3+1]+29u*rgb[i*3+2])>>8;
}
void I_FinishUpdate(void) {
    static const uint8_t bayer[4][4]={{0,8,2,10},{12,4,14,6},{3,11,1,9},{15,7,13,5}};
    memset(oled,0,sizeof(oled));
    for(unsigned y=0;y<64;y++)for(unsigned x=0;x<128;x++){
        unsigned l=shade[screen[y*SCREEN_HEIGHT/64][x*SCREEN_WIDTH/128]];
        /* Raise shadow detail for monochrome OLED. */
        l=l+(l*(255-l)>>9);
        if(l>(unsigned)bayer[y&3][x&3]*16u+7u)oled[(y/8)*128+x]|=1u<<(y&7);
    }
    oled_draw(oled);
}
void I_StartWipe(void){}
void I_FinishWipe(void){I_FinishUpdate();}
int main(void) {
    board_init();board_banner(1);
    /* Read-only backing store. Wait for the PC; no engine runs yet. */
    while(!request(1,0,cache[0])) {board_banner(1);board_service();}
    tags[0]=0;valid[0]=1;
    if(memcmp(cache[0],"IWAD",4)&&memcmp(cache[0],"PWAD",4))I_Fatal("Not a WAD");
    board_banner(2);W_SetWad((const uint8_t*)WAD_BASE);
    start_ms=board_ms();
    static const char *const argv[]={"femto-doom"};
    D_DoomInit(1,argv);start_ms=board_ms();last_keys_ms=start_ms;
    I_Log("DOOM READY\n");
    for(;;)D_DoomStep();
}
