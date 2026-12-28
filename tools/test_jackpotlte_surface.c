/* Host-only layout and boundary tests. Emit one synthetic record on stdout
 * for check_jackpotlte_surface.py. No device or real task mapping involved. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define A5_FB_WIDTH 1080
#define A5_FB_HEIGHT 2220
#include "jackpotlte_surface.h"

int main(void)
{
    struct a8_surface_reply out, saved;
    const uint32_t pitch = 4352;
    const uint64_t addr = 0x500000000ull;
    const uint64_t span = ((uint64_t)pitch * A5_FB_HEIGHT + 16383) & ~16383ull;
    memset(&out, 0xa5, sizeof(out));
    memcpy(&saved, &out, sizeof(out));
#define CHECK(id,w,h,s,a,n) a8_surface_describe(&out, sizeof(out), id, w, h, s, a, n)
    assert(!a8_surface_describe(NULL, sizeof(out), 1, 1, 1, 4, addr, 16384));
    assert(!a8_surface_describe(&out, sizeof(out)-1, 1, 1, 1, 4, addr, 16384));
    assert(!CHECK(0, 1080, 2220, pitch, addr, span));
    assert(!CHECK(1, 0, 2220, pitch, addr, span));
    assert(!CHECK(1, 1081, 2220, pitch, addr, span));
    assert(!CHECK(1, 1080, 0, pitch, addr, span));
    assert(!CHECK(1, 1080, 2221, pitch, addr, span));
    assert(!CHECK(1, 1080, 2220, 4316, addr, span));
    assert(!CHECK(1, 1080, 2220, 4351, addr, span));
    assert(!CHECK(1, 1080, 2220, UINT32_MAX - 3u, addr, span));
    assert(!CHECK(1, 1080, 2220, pitch, 0, span));
    assert(!CHECK(1, 1080, 2220, pitch, addr + 1, span));
    assert(!CHECK(1, 1080, 2220, pitch, UINT64_MAX - 16383, span));
    assert(!CHECK(1, 1080, 2220, pitch, addr, span - 1));
    assert(!CHECK(1, 1080, 2220, pitch, addr, span + 16384));
    assert(!memcmp(&out, &saved, sizeof(out)));
    assert(CHECK(1, 1, 1, 4, addr, 16384));
    assert(out.width == 1 && out.height == 1 && out.allocation == 16384);
    memset(&out, 0xa5, sizeof(out));
    assert(CHECK(0x103, 1080, 2220, pitch, addr, span));
    assert(out.address == addr && out.surface_id == 0x103 && out.allocation == span);
    assert(!out.planes && !out.offset && out.format == 0x42475241u);
    assert(fwrite(&out, sizeof(out), 1, stdout) == 1);
    return 0;
}
