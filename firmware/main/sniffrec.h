/* The recording format of SNIFF, written from C. See docs/FORMAT.md.
 * Plain C99, no board needed. This file and sniffrec.c are what the tests on the PC compile. */
#ifndef SNIFFREC_H
#define SNIFFREC_H

#include <stddef.h>
#include <stdint.h>

#define SNIFFREC_MAX_CHANNELS 16

typedef void (*sniffrec_write)(void *where, const uint8_t *data, size_t size);

typedef struct {
    sniffrec_write write;
    void *where;
    uint64_t total;    /* samples so far */
    uint32_t crc;
    uint8_t channels;
} sniffrec;

/* pins: the GPIO number of each channel, or 255. Returns 0, or -1 if the numbers make no sense. */
int sniffrec_begin(sniffrec *r, sniffrec_write write, void *where, uint32_t rate, const uint8_t *pins, uint8_t channels, int has_gaps);
/* The wires kept these levels for this many samples. Bit 0 is channel 0. */
void sniffrec_level(sniffrec *r, uint32_t samples, uint16_t levels);
/* The recorder was too slow and missed this many samples. */
void sniffrec_lost(sniffrec *r, uint32_t samples);
void sniffrec_end(sniffrec *r);

#endif
