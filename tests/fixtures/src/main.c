#include <stdint.h>

uint32_t crc32(const uint8_t *data, uint32_t length);
int filter_step(int sample);
int log_line(const char *text, int value);

uint32_t boot_count = 1;                /* .data: flash and RAM */
static uint8_t buffer[256];             /* .bss; log.c has a static "buffer" too */
volatile int adc;

static const int16_t sine[64] = { 0, 98, 195, 290, 382, 471, 555, 634, 707, 773, 831, 881, 923 };

#ifdef V2
/* The growth: a 1 KiB table and a handler that uses it. */
const uint8_t font[1024] = { 1, 2, 3, 4 };
__attribute__((noinline)) int draw_text(int x)
{
    int sum = 0;
    for (int i = 0; i < 1024; i++)
        sum += font[(i * x) & 1023];
    return sum;
}
#else
__attribute__((noinline)) int blink(int x) { return adc ^ (x << 3); }
#endif

/* Called with one constant only: GCC specialises it to scale.constprop.0. */
static __attribute__((noinline)) int scale(int value, int factor)
{
    int out = 0;
    for (int i = 0; i < factor; i++)
        out += sine[(value + i) & 63] / (i + 1);
    return out;
}

__attribute__((section(".ramfunc"), noinline)) void flash_wait(void)
{
    while (adc & 1) { }
}

int main(void)
{
    for (;;) {
        buffer[adc & 255] = (uint8_t)adc;
        int s = filter_step(scale(adc, 16));
#ifdef V2
        s += scale(adc, s) + draw_text(s);
#else
        s += blink(s);
#endif
        log_line("sample", s + (int)crc32(buffer, sizeof buffer));
        flash_wait();
        boot_count++;
    }
}
