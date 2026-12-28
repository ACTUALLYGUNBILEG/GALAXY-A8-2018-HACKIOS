/* Kernel-only display provider for SM-A530N. No user client or raw physical mapping. */
#ifndef JACKPOTLTE_DISPLAY_H
#define JACKPOTLTE_DISPLAY_H
#include <IOKit/IOService.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLocks.h>

class A8Display : public IOService {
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
