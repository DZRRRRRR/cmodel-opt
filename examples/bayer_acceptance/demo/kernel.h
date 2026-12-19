#include <stddef.h>
#include <stdint.h>

#ifndef INTERPOLATED_OFFSET
#define INTERPOLATED_OFFSET 0
#endif

#ifndef BAD_HIGHLIGHT
#define BAD_HIGHLIGHT 0
#endif

#ifndef BAD_PHOTOSITE
#define BAD_PHOTOSITE 0
#endif

#ifndef BAND_WIDTH
#define BAND_WIDTH 0
#endif

#ifndef BAND_OFFSET
#define BAND_OFFSET 0
#endif

/* Synthetic achromatic fixture. The photosite intensity reconstructs all three
 * channels for these scenes. All compiled variants use this same CModel ABI. */
void bayer_fixture(const uint16_t *raw, uint16_t *rgb, size_t width, size_t height,
                   unsigned phase_channels)
{
    const size_t size = width * height;
    for (size_t i = 0; i < size; ++i)
        for (unsigned channel = 0; channel < 3; ++channel)
            rgb[3 * i + channel] = raw[i];

#if INTERPOLATED_OFFSET || BAD_HIGHLIGHT || BAD_PHOTOSITE
    if (width > 100 && height > 100) {
        const size_t location = 3 * (100 * width + 100);
        const unsigned photosite = phase_channels & 3;
        /* Single interpolated-component residual. */
        rgb[location + (photosite + 1) % 3] += INTERPOLATED_OFFSET;

        /* A high-intensity corner case deliberately alters a measured sample. */
        if (raw[0] >= 500)
            rgb[location + photosite] += BAD_HIGHLIGHT;
        rgb[location + photosite] += BAD_PHOTOSITE;
    }
#endif

#if BAND_OFFSET
    /* The flat band is separated from every scored edge and texture tile. */
    if (width >= BAND_WIDTH && height > 123) {
        const size_t first = (width - BAND_WIDTH) / 2;
        for (size_t y = 100; y < 124; ++y) {
            for (size_t x = first; x < first + BAND_WIDTH; ++x) {
                const unsigned phase = 2 * (y % 2) + (x % 2);
                const unsigned photosite = (phase_channels >> (2 * phase)) & 3;
                const size_t location = 3 * (y * width + x);
                for (unsigned channel = 0; channel < 3; ++channel) {
                    /* Green has twice as many sampled CFA sites as R or B. */
                    const unsigned offset = BAND_OFFSET + (channel == 1 ? 3 : 0);
                    if (channel != photosite)
                        rgb[location + channel] += offset;
                }
            }
        }
    }
#endif

    (void)phase_channels;
}
