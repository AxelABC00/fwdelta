#include <stdint.h>

#ifdef V2
#define LOG_SIZE 512
#else
#define LOG_SIZE 128
#endif

static volatile char buffer[LOG_SIZE];   /* main.c has a static "buffer" too */
static unsigned head;

int log_line(const char *text, int value)
{
    while (*text)
        buffer[head++ % LOG_SIZE] = *text++;
    for (int shift = 28; shift >= 0; shift -= 4)
        buffer[head++ % LOG_SIZE] = "0123456789abcdef"[(value >> shift) & 15];
    return (int)head;
}
