#include "sniffrec.h"

static void put(sniffrec *r, const uint8_t *data, size_t size)
{
    for (size_t i = 0; i < size; i++) {
        r->crc ^= data[i];
        for (int bit = 0; bit < 8; bit++)
            r->crc = r->crc >> 1 ^ (0xEDB88320u & (0u - (r->crc & 1u)));
    }
    r->write(r->where, data, size);
}

static size_t number(uint8_t *out, uint32_t value)
{
    size_t size = 0;
    while (value > 127) {
        out[size++] = (uint8_t)(value & 127) | 128;
        value >>= 7;
    }
    out[size++] = (uint8_t)value;
    return size;
}

static void little(uint8_t *out, uint64_t value, int size)
{
    for (int i = 0; i < size; i++)
        out[i] = (uint8_t)(value >> (8 * i));
}

int sniffrec_begin(sniffrec *r, sniffrec_write write, void *where, uint32_t rate, const uint8_t *pins, uint8_t channels, int has_gaps)
{
    uint8_t head[16] = {'S', 'N', 'I', 'F', 'F', 'R', 'E', 'C', 1};
    if (channels < 1 || channels > SNIFFREC_MAX_CHANNELS || rate == 0)
        return -1;
    r->write = write;
    r->where = where;
    r->total = 0;
    r->crc = 0xFFFFFFFFu;
    r->channels = channels;
    head[9] = channels;
    head[10] = has_gaps ? 1 : 0;
    little(head + 12, rate, 4);
    put(r, head, sizeof head);
    put(r, pins, channels);
    return 0;
}

void sniffrec_level(sniffrec *r, uint32_t samples, uint16_t levels)
{
    uint8_t out[7];
    if (samples == 0)
        return; /* a zero would start a control record */
    size_t size = number(out, samples);
    out[size++] = (uint8_t)levels;
    if (r->channels > 8)
        out[size++] = (uint8_t)(levels >> 8);
    put(r, out, size);
    r->total += samples;
}

void sniffrec_lost(sniffrec *r, uint32_t samples)
{
    uint8_t out[7] = {0, 1};
    put(r, out, 2 + number(out + 2, samples));
    r->total += samples;
}

void sniffrec_end(sniffrec *r)
{
    uint8_t out[10] = {0, 0}, check[4];
    little(out + 2, r->total, 8);
    put(r, out, sizeof out);
    little(check, r->crc ^ 0xFFFFFFFFu, 4);
    r->write(r->where, check, 4);
}
