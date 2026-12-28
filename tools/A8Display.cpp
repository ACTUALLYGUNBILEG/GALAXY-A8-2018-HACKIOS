/* SM-A530N DECON_F scanout through the bootloader's existing framebuffer. */
#include <pexpert/arm64/board_config.h>
#if defined(A5XELTE)
#include "A8Display.h"
#include <IOKit/IOMapTypes.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOUserClient.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSData.h>
#include <libkern/libkern.h>
extern "C" {
#include <arm64/sweet_early.h>
}

OSDefineMetaClassAndStructors(IOMobileFramebuffer, IOService);
OSDefineMetaClassAndStructors(A8Display, IOMobileFramebuffer);

/* No IOConnectMapMemory, surface ports, frame submission or notifications.
 * Only clients with the display entitlement may query the internal panel. */
class IOMobileFramebufferUserClient : public IOUserClient2022 {
	OSDeclareDefaultStructors(IOMobileFramebufferUserClient);
	static IOReturn query(OSObject *, void *, IOExternalMethodArguments *);

public:
	using IOUserClient2022::initWithTask;
	bool initWithTask(task_t task, void *token, UInt32 type,
	    OSDictionary *properties) APPLE_KEXT_OVERRIDE;
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	IOReturn clientClose() APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector,
	    IOExternalMethodArgumentsOpaque *arguments) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(IOMobileFramebufferUserClient, IOUserClient2022);
static const char a8DisplayEntitlement[] = "com.apple.internal.display-params-access-privileged";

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

/* Called from the PID 1 heartbeat, after the driver has returned from start.
 * Use the framework's class lookup without opening a privileged connection. */
extern "C" int
a8_display_match(void)
{
	OSDictionary *dict = IOService::serviceMatching("IOMobileFramebuffer");
	if (!dict) {
		return 0;
	}
	IOService *found = IOService::copyMatchingService(dict);
	dict->release();
	if (!found) {
		return 0;
	}
	bool ok = OSDynamicCast(A8Display, found) != nullptr && !found->isInactive();
	found->release();
	return ok;
}

bool
IOMobileFramebufferUserClient::initWithTask(task_t task, void *token,
    UInt32 type, OSDictionary *properties)
{
	return task && type == 0 && IOUserClient2022::initWithTask(task, token, type, properties);
}

bool
IOMobileFramebufferUserClient::start(IOService *provider)
{
	return OSDynamicCast(A8Display, provider) && !provider->isInactive() &&
	    IOUserClient2022::start(provider) &&
	    setProperty(kIOUserClientDefaultLockingKey, true) &&
	    setProperty(kIOUserClientDefaultLockingSetPropertiesKey, true) &&
	    setProperty(kIOUserClientDefaultLockingSingleThreadExternalMethodKey, true) &&
	    setProperty(kIOUserClientEntitlementsKey, a8DisplayEntitlement);
}

IOReturn
IOMobileFramebufferUserClient::clientClose()
{
	terminate();
	return kIOReturnSuccess;
}

IOReturn
IOMobileFramebufferUserClient::externalMethod(uint32_t selector,
    IOExternalMethodArgumentsOpaque *arguments)
{
	/* Check both connection owner and caller. Never report success for an
	 * unimplemented swap, surface, wait or display control operation. */
	static const IOExternalMethodDispatch2022 methods[] = {
		{ query, 0, 0, 1, 0, 0, a8DisplayEntitlement },
		{ query, 0, 0, 2, 0, 0, a8DisplayEntitlement },
	};
	if (selector != 7 && selector != 8 && selector != 18) {
		return kIOReturnUnsupported;
	}
	if (!arguments || isInactive() || a8_display_status() != 471) {
		return kIOReturnNotReady;
	}
	return dispatchExternalMethod(selector == 8 ? 1 : 0, arguments,
	           methods, sizeof(methods) / sizeof(methods[0]), this, nullptr);
}

IOReturn
IOMobileFramebufferUserClient::query(OSObject *, void *, IOExternalMethodArguments *args)
{
	if (!args || !args->scalarOutput || args->structureInputDescriptor ||
	    args->structureOutputDescriptor || args->structureVariableOutputData ||
	    args->asyncWakePort || args->scalarInputCount || args->structureInputSize ||
	    args->structureOutputSize) {
		return kIOReturnBadArgument;
	}
	switch (args->selector) {
	case 7: /* Stable ID of the single internal panel. */
	case 18: /* Main display. */
		if (args->scalarOutputCount != 1) {
			return kIOReturnBadArgument;
		}
		args->scalarOutput[0] = 1;
		break;
	case 8:
		if (args->scalarOutputCount != 2) {
			return kIOReturnBadArgument;
		}
		args->scalarOutput[0] = A5_FB_WIDTH;
		args->scalarOutput[1] = A5_FB_HEIGHT;
		break;
	default:
		return kIOReturnUnsupported;
	}
	return kIOReturnSuccess;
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
	if (!IOMobileFramebuffer::start(provider)) {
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
	    !setProperty("PixelFormat", "BGRA") ||
	    !setProperty("external", false) ||
	    !setProperty(kIOUserClientClassKey, "IOMobileFramebufferUserClient")) {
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
	IOMobileFramebuffer::stop(provider);
}

void
A8Display::free(void)
{
	if (fLock) {
		IOLockFree(fLock);
		fLock = nullptr;
	}
	IOMobileFramebuffer::free();
}
#endif
