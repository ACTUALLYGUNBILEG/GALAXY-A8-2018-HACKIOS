/* cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined test_jackpotlte_scanout.c */
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#define A5_FB_WIDTH 1080
#define A5_FB_HEIGHT 2220
#define A5_FB_STRIDE 4320
#define A5_FB_2M_BLOCKS 10
#include "jackpotlte_scanout.h"

int main(void)
{
	const size_t capacity = A5_FB_2M_BLOCKS * (2u << 20);
	const size_t visible = A5_FB_STRIDE * A5_FB_HEIGHT;
	const size_t words = visible / 4;
	const uint32_t pitch = A5_FB_STRIDE + 32;
	const size_t span = (A5_FB_HEIGHT - 1) * pitch + A5_FB_STRIDE;
	uint32_t *all = malloc(capacity + 8);
	uint32_t *src = malloc(span);
	uint32_t *want = calloc(1, capacity + 8);
	assert(all && src && want);
	uint32_t *dst = all + 1;
	memset(all, 0xa5, capacity + 8);
	memset(want, 0xa5, capacity + 8);
	for (size_t i = 0; i < span / 4; i++) {
		src[i] = (uint32_t)i ^ 0xb3a57463u;
	}
#define SAME() assert(memcmp(all, want, capacity + 8) == 0)
#define PRESENT(n,s,x,y,w,h) a8_copy_rect(dst, src, n, s, x, y, w, h)
	assert(!a8_copy_rect(NULL, src, span, pitch, 0, 0, 1, 1));
	assert(!a8_copy_rect(dst, NULL, span, pitch, 0, 0, 1, 1));
	assert(!a8_copy_rect(dst, (uint32_t *)((char *)src + 1), span, pitch, 0, 0, 1, 1));
	assert(!a8_copy_rect(dst, (uint32_t *)(UINTPTR_MAX - 3), span, pitch, 0, 0, 1, 1));
	assert(!PRESENT(span, pitch, 0, 0, 0, 1));
	assert(!PRESENT(span, pitch, 0, 0, 1, 0));
	assert(!PRESENT(span, pitch - 1, 0, 0, 1, 1));
	assert(!PRESENT(span, 4, 0, 0, 2, 1));
	assert(!PRESENT(span - 1, pitch, 0, 0, 1080, 2220));
	assert(!PRESENT(span, pitch, 1079, 0, 2, 1));
	assert(!PRESENT(span, pitch, 0, 2219, 1, 2));
	assert(!PRESENT(span, pitch, 0, UINT32_MAX, 2, 1));
	assert(!PRESENT(span, pitch, UINT32_MAX, 0, 2, 1));
	assert(!PRESENT(span, pitch, 0, 0, UINT32_MAX, 1));
	assert(!PRESENT(span, pitch, 0, 0, 1, UINT32_MAX));
	assert(!PRESENT(span, UINT32_MAX - 3, 0, 0, 1, 2));
	SAME();
	assert(PRESENT(4, 4, 1079, 2219, 1, 1));
	want[words] = src[0];
	SAME();
	assert(PRESENT(32, 20, 3, 1, 3, 2));
	memcpy(want + 1 + 1080 + 3, src, 12);
	memcpy(want + 1 + 2160 + 3, src + 5, 12);
	SAME();
	assert(PRESENT(span, pitch, 0, 0, 1080, 2220));
	for (unsigned int i = 0; i < 2220; i++) {
		memcpy(want + 1 + i * 1080, src + i * (pitch / 4), 4320);
	}
	SAME();
	/* An exact-size last row has no backing padding. */
	uint32_t *snapshot = malloc(span);
	assert(snapshot);
	memset(snapshot, 0x5a, span);
	assert(!a8_frame_readback(NULL, snapshot, span, pitch, 0));
	assert(!a8_frame_readback(dst, NULL, span, pitch, 0));
	assert(!a8_frame_readback(dst, (uint32_t *)((char *)snapshot + 1), span, pitch, 0));
	assert(!a8_frame_readback(dst, (uint32_t *)(UINTPTR_MAX - 3), span, pitch, 0));
	assert(!a8_frame_readback(dst, snapshot, span, pitch - 1, 0));
	assert(!a8_frame_readback(dst, snapshot, span, A5_FB_STRIDE - 4, 0));
	assert(!a8_frame_readback(dst, snapshot, span - 1, pitch, 0));
	assert(snapshot[0] == 0x5a5a5a5au);
	assert(a8_frame_readback(dst, snapshot, span, pitch, 0));
	for (size_t i = 0; i < span / 4; i++) {
		assert(snapshot[i] == (i % (pitch / 4) < A5_FB_WIDTH ? src[i] : 0x5a5a5a5au));
	}
	assert(a8_frame_readback(dst, snapshot, span, pitch, 1));
	dst[words - 1] ^= 1;
	assert(!a8_frame_readback(dst, snapshot, span, pitch, 1));
	dst[words - 1] ^= 1;
	assert(a8_frame_readback(dst, snapshot, span, pitch, 1));
	SAME();
	free(snapshot);
	free(want);
	free(src);
	free(all);
	puts("A8 scanout copy and readback passed, padding and guards intact, last-pixel change detected");
	return 0;
}
