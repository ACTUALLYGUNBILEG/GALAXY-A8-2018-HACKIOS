/* Single-owner packed BGRA layout for the A8. No caller addresses, global
 * IDs or framebuffer mappings are allocated here. Intended for use with a
 * separately owned buffer and a task-local mapping managed by IOKit.
 */
#ifndef JACKPOTLTE_SURFACE_H
#define JACKPOTLTE_SURFACE_H
#include <stdint.h>

#define A8_SURFACE_BGRA 0x42475241u
#define A8_SURFACE_REPLY_SIZE 0xa68u
#define A8_SURFACE_PAGE 16384u

/* Fixed prefix consumed by the non-planar 20H392 client constructor.
 * The full result has room for plane data. Keep unused fields zero. */
struct a8_surface_reply {
    uint64_t address;
    uint64_t reserved[2];
    uint32_t surface_id;
    uint32_t allocation;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t offset;
    uint32_t format;
    uint32_t unused;
    uint32_t planes;
    uint32_t reserved2;
    uint16_t element_bytes;
    uint8_t element_width;
    uint8_t element_height;
    uint8_t padding[A8_SURFACE_REPLY_SIZE - 0x44];
};

#if defined(__cplusplus)
static_assert(sizeof(a8_surface_reply) == A8_SURFACE_REPLY_SIZE, "unexpected surface layout");
#else
_Static_assert(sizeof(struct a8_surface_reply) == A8_SURFACE_REPLY_SIZE, "unexpected surface layout");
#endif

/* Both the kernel buffer and framework layout use the user page size. */
static inline uint32_t
a8_surface_size(uint32_t width, uint32_t height, uint32_t stride)
{
    if (!width || width > A5_FB_WIDTH || !height || height > A5_FB_HEIGHT ||
        stride < width * 4u || (stride & 3u) || stride > (A5_FB_WIDTH * 4u + 255u)) {
        return 0;
    }
    uint64_t n = (uint64_t)stride * height;
    n = (n + A8_SURFACE_PAGE - 1u) & ~(uint64_t)(A8_SURFACE_PAGE - 1u);
    return n <= UINT32_MAX ? (uint32_t)n : 0;
}

/* A task-local mapped buffer must already exist. Its lifetime and ownership
 * are separate from the layout calculation. This function is never passed a
 * user pointer to write to. Reject a nonzero plane count or pixel offset by
 * construction. Only return the exact number of task pages needed. */
static inline int
a8_surface_describe(struct a8_surface_reply *out, uint64_t out_size,
    uint32_t identifier, uint32_t width, uint32_t height, uint32_t stride,
    uint64_t mapped_address, uint64_t mapped_length)
{
    uint32_t n = a8_surface_size(width, height, stride);
    if (!out || out_size != sizeof(*out) || !identifier ||
        !mapped_address || (mapped_address & (A8_SURFACE_PAGE - 1u)) ||
        !n || n != mapped_length || mapped_address > (1ull << 36) - n) {
        return 0;
    }
    /* Write only after validation. Clear all unused fields and plane data. */
    __builtin_memset(out, 0, sizeof(*out));
    out->address = mapped_address;
    out->surface_id = identifier;
    out->allocation = (uint32_t)n;
    out->width = width;
    out->height = height;
    out->stride = stride;
    out->format = A8_SURFACE_BGRA;
    out->element_bytes = 4;
    out->element_width = 1;
    out->element_height = 1;
    return 1;
}
#endif
