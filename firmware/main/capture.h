/* The recording loop, kept apart from the board so that a PC can run it too.
 *
 * Before including this file, define
 *   CAPTURE_NOW()   a counter that runs at a fixed speed and may wrap around (uint32_t)
 *   CAPTURE_READ()  the levels of all pins at this moment, one bit per pin (uint32_t)
 */
#ifndef CAPTURE_H
#define CAPTURE_H

#include <stddef.h>
#include <stdint.h>
#include "sniffrec.h"

#ifndef CAPTURE_PLACE
#define CAPTURE_PLACE
#endif

typedef struct {
    uint32_t at;     /* sample number */
    uint32_t levels; /* raw pin levels from here on */
    uint32_t lost;   /* samples missed just before */
} capture_event;

/* Takes up to `samples` samples, one every `step` ticks, and notes only the changes.
 * Being late by a whole sample is noted too, never hidden. Returns the number of events; *taken is the length. */
static size_t CAPTURE_PLACE capture_run(capture_event *events, size_t room, uint32_t wanted, uint32_t step, uint32_t samples, uint32_t *taken)
{
    uint32_t before = CAPTURE_READ() & wanted;
    uint32_t next = CAPTURE_NOW();
    uint32_t n = 0;
    size_t count = 0;

    events[count++] = (capture_event){0, before, 0};
    while (n < samples && count < room) {
        uint32_t late;
        while ((int32_t)((late = CAPTURE_NOW()) - next) < 0) {
        }
        late -= next;
        uint32_t missed = late >= step ? late / step : 0;
        uint32_t levels = CAPTURE_READ() & wanted;
        n += missed;
        if (missed || levels != before) {
            events[count++] = (capture_event){n, levels, missed};
            before = levels;
        }
        n++;
        next += (missed + 1) * step;
    }
    *taken = n;
    return count;
}

/* From raw events to a file. pins[i] is the pin of channel i. */
static void capture_save(sniffrec *r, const capture_event *events, size_t count, uint32_t taken, const uint8_t *pins, uint8_t channels)
{
    for (size_t i = 0; i < count; i++) {
        uint16_t mask = 0;
        uint32_t until = i + 1 < count ? events[i + 1].at - events[i + 1].lost : taken;
        for (uint8_t c = 0; c < channels; c++)
            mask |= (uint16_t)((events[i].levels >> pins[c] & 1u) << c);
        if (events[i].lost)
            sniffrec_lost(r, events[i].lost);
        sniffrec_level(r, until - events[i].at, mask);
    }
}

#endif
