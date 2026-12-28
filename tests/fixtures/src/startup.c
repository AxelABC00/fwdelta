#include <stdint.h>

extern uint32_t stack_top;
extern int main(void);

void reset_handler(void)
{
    main();
    for (;;) { }
}

void default_handler(void) { for (;;) { } }

/* Two aliases of one function: 3 symbols, one set of bytes. */
void uart_handler(void) __attribute__((weak, alias("default_handler")));
void spi_handler(void) __attribute__((weak, alias("default_handler")));

__attribute__((section(".isr_vector"), used))
void (*const vectors[8])(void) = {
    (void (*)(void))&stack_top, reset_handler, default_handler, default_handler,
    default_handler, default_handler, uart_handler, spi_handler,
};
