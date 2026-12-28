/* SM-A530N display. Pixel access stays in the kernel. */
#ifndef JACKPOTLTE_DISPLAY_H
#define JACKPOTLTE_DISPLAY_H
#include <IOKit/IOService.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLocks.h>

/* IOServiceMatching in the 20H392 framework matches this superclass.
 * The hardware driver, canvas geometry and framebuffer are A8-specific. */
class IOMobileFramebuffer : public IOService {
	OSDeclareDefaultStructors(IOMobileFramebuffer);
};

class A8Display : public IOMobileFramebuffer {
	OSDeclareDefaultStructors(A8Display);
	IOLock *fLock = nullptr;
	bool fOnline = false;
	bool checkLastRow();

public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	void stop(IOService *provider) APPLE_KEXT_OVERRIDE;
	void free(void) APPLE_KEXT_OVERRIDE;

	/* Synchronous transfer from byte zero of an owned packed BGRA buffer.
	 * Call at thread context. Keep the buffer immutable until return. */
	virtual bool present(IOBufferMemoryDescriptor *buffer, uint32_t stride,
	    uint32_t x, uint32_t y, uint32_t width, uint32_t height);
};
#endif
