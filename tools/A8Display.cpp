/* SM-A530N DECON_F scanout through the bootloader's existing framebuffer. */
#include <pexpert/arm64/board_config.h>
#if defined(A5XELTE)
#include "A8Display.h"
#include <IOKit/IOMapTypes.h>
#include <libkern/c++/OSData.h>
#include <libkern/libkern.h>
extern "C" {
#include <arm64/sweet_early.h>
}

OSDefineMetaClassAndStructors(A8Display, IOService);

static unsigned int a8_display_state = 475;

static void
a8_set_display_state(unsigned int state)
{
	__atomic_store_n(&a8_display_state, state, __ATOMIC_RELEASE);
}

extern "C" unsigned int
a8_display_status(void)
{
	return __atomic_load_n(&a8_display_state, __ATOMIC_ACQUIRE);
}

static bool
a8_dimension(IOService *provider, const char *name, uint32_t expected)
{
	OSData *data = OSDynamicCast(OSData, provider->getProperty(name));
	return data && data->getLength() == sizeof(expected) &&
	       !memcmp(data->getBytesNoCopy(), &expected, sizeof(expected));
}

bool
A8Display::present(IOBufferMemoryDescriptor *buffer, uint32_t stride,
    uint32_t x, uint32_t y, uint32_t width, uint32_t height)
{
	if (!buffer || !fLock) {
		return false;
	}
	const IOByteCount length = buffer->getLength();
	if (!length || length > buffer->getCapacity()) {
		return false;
	}
	IOMemoryMap *map = buffer->map(kIOMapReadOnly);
	if (!map) {
		return false;
	}
	IOLockLock(fLock);
	bool ok = fOnline && map->getLength() >= length &&
	    a8_scanout_present((const uint32_t *)(uintptr_t)map->getAddress(),
	    length, stride, x, y, width, height);
	IOLockUnlock(fLock);
	map->release();
	return ok;
}

/* Pass an existing row through the same descriptor/map path as future
 * clients. The console ends at row 2207. Leave every pixel as found. */
bool
A8Display::checkLastRow()
{
	const uint32_t bytes = A5_FB_WIDTH * 4u;
	IOBufferMemoryDescriptor *line = IOBufferMemoryDescriptor::withCapacity(bytes, kIODirectionOut);
	if (!line) {
		return false;
	}
	uint32_t *pixels = (uint32_t *)line->getBytesNoCopy(0, bytes);
	bool ok = a8_scanout_last_row(pixels, bytes, 0) &&
	    present(line, bytes, 0, A5_FB_HEIGHT - 1u, A5_FB_WIDTH, 1) &&
	    a8_scanout_last_row(pixels, bytes, 1);
	line->release();
	return ok;
}

bool
A8Display::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	if (!a8_dimension(provider, "canvas-width", A5_FB_WIDTH) ||
	    !a8_dimension(provider, "canvas-height", A5_FB_HEIGHT)) {
		a8_set_display_state(472);
		return false;
	}
	fLock = IOLockAlloc();
	if (!fLock || !setProperty("Width", (unsigned long long)A5_FB_WIDTH, 32) ||
	    !setProperty("Height", (unsigned long long)A5_FB_HEIGHT, 32) ||
	    !setProperty("BytesPerRow", (unsigned long long)A5_FB_STRIDE, 32) ||
	    !setProperty("PixelFormat", "BGRA")) {
		a8_set_display_state(473);
		return false;
	}
	fOnline = true;
	if (!checkLastRow()) {
		fOnline = false;
		a8_set_display_state(474);
		return false;
	}
	registerService();
	a8_set_display_state(471);
	return true;
}

void
A8Display::stop(IOService *provider)
{
	if (fLock) {
		IOLockLock(fLock);
		fOnline = false;
		IOLockUnlock(fLock);
	}
	a8_set_display_state(476);
	IOService::stop(provider);
}

void
A8Display::free(void)
{
	if (fLock) {
		IOLockFree(fLock);
		fLock = nullptr;
	}
	IOService::free();
}
#endif
