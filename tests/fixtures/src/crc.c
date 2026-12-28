/* Goes into libutil.a, so that archives can be tested. */
#include <stdint.h>

uint32_t crc32(const uint8_t *data, uint32_t length)
{
    uint32_t crc = 0xffffffffu;
    while (length--) {
        crc ^= *data++;
        for (int i = 0; i < 8; i++)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}
