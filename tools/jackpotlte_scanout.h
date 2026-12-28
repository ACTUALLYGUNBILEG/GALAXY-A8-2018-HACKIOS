/* Internal A8 scanout routines. The caller holds a kernel mapping for the
 * complete source. The destination is always the existing DECON_F alias.
 * Strides and lengths are in bytes. Pixels are packed, little-endian BGRA.
 */
#ifndef JACKPOTLTE_SCANOUT_H
#define JACKPOTLTE_SCANOUT_H
#include <stdint.h>

_Static_assert(A5_FB_STRIDE >= A5_FB_WIDTH * 4 && A5_FB_STRIDE % 4 == 0,
    "invalid A8 row geometry");
_Static_assert(A5_FB_STRIDE * A5_FB_HEIGHT <= A5_FB_2M_BLOCKS * (2u << 20),
    "visible pixels exceed A8 handoff");

static int
a8_copy_rect(volatile uint32_t *dst, const uint32_t *src, uint64_t length,
    uint32_t stride, uint32_t x, uint32_t y, uint32_t width, uint32_t height)
{
	if (!dst || !src || ((uintptr_t)src & 3u) || (stride & 3u) ||
	    !width || !height || x >= A5_FB_WIDTH || y >= A5_FB_HEIGHT ||
	    width > A5_FB_WIDTH - x || height > A5_FB_HEIGHT - y ||
	    stride < width * 4u) {
		return 0;
	}
	/* Only the final visible pixel must be backed, not the last row's pad. */
	uint64_t needed = (uint64_t)(height - 1u) * stride + width * 4u;
	if (needed > length || (uintptr_t)src > UINTPTR_MAX - needed) {
		return 0;
	}
	for (uint32_t row = 0; row < height; row++) {
		volatile uint32_t *out = dst + (y + row) * (A5_FB_STRIDE / 4u) + x;
		const uint32_t *in = src + (uint64_t)row * (stride / 4u);
		for (uint32_t col = 0; col < width; col++) {
			out[col] = in[col];
		}
	}
	return 1;
}
#endif
