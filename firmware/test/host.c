/* Runs the recorder's loop on a PC, with a pretend clock and pretend pins.
 *
 *   host wave.txt step samples room stall_every stall_ticks > out.sniff
 *
 * wave.txt: number of channels, then for each channel its first level, the number of changes, and their times in ticks.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static uint32_t now_ticks, stall_every, stall_ticks, reads;
static struct { int level; long count, next; uint32_t *at; } wire[32];
static int wires;
static const uint32_t FIRST = 0xFFFFF000u; /* the counter wraps around soon after the start */

static uint32_t pretend_now(void) { now_ticks += 3; return FIRST + now_ticks; }
static uint32_t pretend_read(void)
{
    uint32_t levels = 0xA5000000u; /* pins nobody asked for */
    now_ticks += 5;
    if (stall_every && ++reads % stall_every == 0)
        now_ticks += stall_ticks;
    for (int i = 0; i < wires; i++) {
        while (wire[i].next < wire[i].count && wire[i].at[wire[i].next] <= now_ticks) {
            wire[i].next++;
            wire[i].level ^= 1;
        }
        levels |= (uint32_t)wire[i].level << (i + 3);
    }
    return levels;
}

#define CAPTURE_NOW() pretend_now()
#define CAPTURE_READ() pretend_read()
#include "../main/capture.h"

static void to_file(void *where, const uint8_t *data, size_t size) { fwrite(data, 1, size, (FILE *)where); }

int main(int argc, char **argv)
{
    FILE *in = argc == 7 ? fopen(argv[1], "r") : NULL;
    if (!in || fscanf(in, "%d", &wires) != 1 || wires < 1 || wires > 16)
        return 2;
    uint8_t pins[16];
    uint32_t wanted = 0, taken = 0;
    for (int i = 0; i < wires; i++) {
        if (fscanf(in, "%d %ld", &wire[i].level, &wire[i].count) != 2)
            return 2;
        wire[i].at = malloc((size_t)(wire[i].count + 1) * sizeof(uint32_t));
        for (long k = 0; k < wire[i].count; k++)
            if (fscanf(in, "%u", &wire[i].at[k]) != 1)
                return 2;
        pins[i] = (uint8_t)(i + 3);
        wanted |= 1u << pins[i];
    }
    uint32_t step = (uint32_t)strtoul(argv[2], NULL, 10), samples = (uint32_t)strtoul(argv[3], NULL, 10);
    size_t room = strtoul(argv[4], NULL, 10);
    stall_every = (uint32_t)strtoul(argv[5], NULL, 10);
    stall_ticks = (uint32_t)strtoul(argv[6], NULL, 10);
    capture_event *events = malloc(room * sizeof *events);
    size_t count = capture_run(events, room, wanted, step, samples, &taken);
    int gaps = 0;
    for (size_t i = 0; i < count; i++)
        gaps |= events[i].lost != 0;
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    sniffrec r;
    if (sniffrec_begin(&r, to_file, stdout, 240000000u / step, pins, (uint8_t)wires, gaps))
        return 3;
    capture_save(&r, events, count, taken, pins, (uint8_t)wires);
    sniffrec_end(&r);
    return 0;
}
