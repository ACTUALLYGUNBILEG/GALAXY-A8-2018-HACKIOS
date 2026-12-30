/*
 * Exynos7885 DesignWare eMMC read-only bring-up.
 *
 * The Samsung bootloader has already selected the eMMC user area and set up
 * its clocks and pads. Do not reset that state or send any write command.
 * Probe mode 3 exports only the first 4 KiB of BOOT to diagnostic md0.
 * a8catalog=1 adds HFSX checks before publishing BOOT and private
 * vnode reads followed by a non-executable mount after devfs for PID 1.
 * The md0 diagnostic remains the only init.
 * A8HFSX selects only a fixed, validated 8 MiB filesystem in BOOT.
 * A8FILE maps a single existing 16 GiB image in ext4 on USERDATA.
 * Only rd=a8file a8ram=1 accepts writes, held in RAM until reboot.
 * No boot argument can specify an arbitrary BOOT offset or size.
 * The host register map and FIFO width rules follow the working downstream
 * dw_mmc / dw_mmc-exynos driver for the SM-A510F.
 */
#if defined(ARM64_BOARD_CONFIG_A5XELTE)
#include <arm64/sweet_early.h>
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/buf.h>
#include <sys/conf.h>
#include <sys/disk.h>
#include <sys/errno.h>
#include <sys/proc.h>
#include <sys/uio.h>
#include <miscfs/devfs/devfs.h>
#include <kern/locks.h>
#include <kern/kalloc.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include <libkern/libkern.h>

extern vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);

#define EMMC_CTRL       0x000u
#define EMMC_PWREN      0x004u
#define EMMC_CLKENA     0x010u
#define EMMC_TMOUT      0x014u
#define EMMC_BLKSIZ     0x01cu
#define EMMC_BYTCNT     0x020u
#define EMMC_INTMASK    0x024u
#define EMMC_CMDARG     0x028u
#define EMMC_CMD        0x02cu
#define EMMC_RINTSTS    0x044u
#define EMMC_STATUS     0x048u
#define EMMC_TCBCNT     0x05cu
#define EMMC_TBBCNT     0x060u
#define EMMC_VERID      0x06cu
#define EMMC_HCON       0x070u
#define EMMC_CLKSEL     0x0a8u /* Exynos7885 64-bit IDMAC register map */

#define CTRL_INT_ENABLE (1u << 4)
#define CTRL_DMA_ENABLE (1u << 5)
#define CTRL_USE_IDMAC  (1u << 25)
#define CTRL_FIFO_RESET (1u << 1)
#define CMD_START       (1u << 31)
#define CMD_HOLD        (1u << 29)
#define CMD_WAIT_DATA   (1u << 13)
#define CMD_DATA        (1u << 9)
#define CMD_RESP_CRC    (1u << 8)
#define CMD_RESP       (1u << 6)
#define INT_DATA_OVER   (1u << 3)
#define INT_CMD_DONE    (1u << 2)
#define INT_RXDR        (1u << 5)
#define INT_ERRORS      ((1u << 12) | (1u << 11) | (1u << 10) | (1u << 9) | \
                         (1u << 8) | (1u << 7) | (1u << 6) | (1u << 1))

static vm_offset_t emmc_regs;
static uint64_t emmc_first_lba, emmc_nsectors;
static char emmc_partition_name[16] = "SYSTEM";
static uint32_t emmc_secsize = DEV_BSIZE;
static uint8_t emmc_bounce[512];
static dev_t emmc_bdev;
static bool emmc_ready;
static bool emmc_diag;
static bool emmc_fixture;
static bool emmc_first_read;
/* Written during setconf, before PID 1. Keep the original probe result
 * when the framebuffer wraps or a later strategy read fails. */
static const char *emmc_probe_detail;
static unsigned int emmc_probe_stage;
static unsigned int emmc_catalog_stage;
static unsigned int emmc_vnode_stage;
static unsigned int emmc_mount_stage;
static const char *emmc_mount_detail;
void jackpotlte_emmc_report_probe(void);

void
jackpotlte_emmc_report_probe(void)
{
	if (emmc_catalog_stage) {
		sweet_early_mark(emmc_catalog_stage, emmc_catalog_stage == 320 ?
		    "v46 HFSX four files PASS" : "v46 HFSX probe FAILED");
	}
	if (emmc_vnode_stage) {
		sweet_early_mark(emmc_vnode_stage, emmc_vnode_stage == 328 ?
		    "v47 vnode reads PASS" : "v47 vnode probe FAILED");
	}
	if (emmc_mount_stage && emmc_mount_detail) {
		sweet_early_mark(emmc_mount_stage, emmc_mount_detail);
	}
	if (emmc_probe_stage && emmc_probe_detail) {
		sweet_early_mark(emmc_probe_stage, emmc_probe_detail);
	}
}

static int
emmc_probe_error(int error, const char *detail)
{
	if (emmc_diag && !emmc_probe_stage) {
		emmc_probe_detail = detail;
	}
	return error;
}

static LCK_GRP_DECLARE(jackpotlte_emmc_grp, "jackpotlte_emmc");
static LCK_MTX_DECLARE(jackpotlte_emmc_lock, &jackpotlte_emmc_grp);
static int jackpotlte_emmc_register(void);

static inline uint32_t
emmc_rd(uint32_t off)
{
	return *(volatile uint32_t *)(emmc_regs + off);
}

static inline void
emmc_wr(uint32_t off, uint32_t value)
{
	*(volatile uint32_t *)(emmc_regs + off) = value;
}

static int
emmc_read_sector(uint32_t lba, uint8_t *sector)
{
	uint8_t data[512] = { 0 };
	uint32_t hcon = emmc_rd(EMMC_HCON);
	uint32_t width = (hcon >> 7) & 7u;
	uint32_t ver = emmc_rd(EMMC_VERID) & 0xffffu;
	uint32_t data_off = ver < 0x240au ? 0x100u : 0x200u;
	uint32_t unit, words, read_words = 0;
	uint32_t ctrl = emmc_rd(EMMC_CTRL);
	uint32_t ints = emmc_rd(EMMC_INTMASK);
	int error = 0;

	if (width > 2 || ver == 0 || ver == 0xffff ||
	    !(emmc_rd(EMMC_PWREN) & 1u) || !(emmc_rd(EMMC_CLKENA) & 1u)) {
		printf("A8 eMMC: host unavailable (ver=%x hcon=%x clk=%x)\n",
		    ver, hcon, emmc_rd(EMMC_CLKENA));
		return emmc_probe_error(ENXIO, width > 2 || ver == 0 || ver == 0xffff ?
		    "eMMC invalid host version or width" :
		    !(emmc_rd(EMMC_PWREN) & 1u) ? "eMMC host power off" : "eMMC host clock off");
	}
	unit = 2u << width;
	words = 512u / unit;
	if (emmc_rd(EMMC_STATUS) & (1u << 9)) {
		printf("A8 eMMC: data path busy; skipping probe\n");
		return EBUSY;
	}

	/* Polled PIO, preserving the bootloader's clock, pads and bus timing. */
	emmc_wr(EMMC_INTMASK, 0);
	emmc_wr(EMMC_CTRL, (ctrl & ~(CTRL_INT_ENABLE | CTRL_DMA_ENABLE |
	    CTRL_USE_IDMAC)) | CTRL_FIFO_RESET);
	for (unsigned i = 0; i < 1000000; i++) {
		if (!(emmc_rd(EMMC_CTRL) & CTRL_FIFO_RESET)) {
			break;
		}
		if (i == 999999) {
			error = emmc_probe_error(ETIMEDOUT, "eMMC FIFO reset timeout");
			goto out;
		}
	}
	/* Known-good Linux attempt23 encoding: counter [31:11], extension [10:8]. */
	emmc_wr(EMMC_TMOUT, 0x573177ffu);
	emmc_wr(EMMC_BLKSIZ, 512);
	emmc_wr(EMMC_BYTCNT, 512);
	emmc_wr(EMMC_RINTSTS, 0xffffffffu);
	emmc_wr(EMMC_CMDARG, lba); /* high-capacity eMMC sector address */
	uint32_t command = CMD_START | CMD_WAIT_DATA | CMD_DATA |
	    CMD_RESP_CRC | CMD_RESP | 17u;
	if ((emmc_rd(EMMC_CLKSEL) >> 16) & 7u) {
		command |= CMD_HOLD;
	}
	emmc_wr(EMMC_CMD, command);
	for (unsigned i = 0; i < 4000000; i++) {
		uint32_t pending = emmc_rd(EMMC_RINTSTS);
		if (pending & INT_ERRORS) {
			printf("A8 eMMC: CMD17 error rint=%x status=%x words=%u/%u tcbc=%u tbbc=%u\n",
			    pending, emmc_rd(EMMC_STATUS), read_words, words,
			    emmc_rd(EMMC_TCBCNT), emmc_rd(EMMC_TBBCNT));
			error = emmc_probe_error(EIO, "eMMC CMD17 transfer error");
			goto out;
		}
		uint32_t fifo = (emmc_rd(EMMC_STATUS) >> 17) & 0x1fffu;
		while (fifo && read_words < words) {
			if (unit == 8) {
				/* Exynos7885 requires paired 32-bit SFR accesses for a 64-bit FIFO unit. */
				uint32_t lo = emmc_rd(data_off);
				uint32_t hi = emmc_rd(data_off + 4);
				uint64_t value = (uint64_t)lo | ((uint64_t)hi << 32);
				memcpy(data + read_words * unit, &value, sizeof(value));
			} else if (unit == 4) {
				uint32_t value = emmc_rd(data_off);
				memcpy(data + read_words * unit, &value, sizeof(value));
			} else {
				uint16_t value = *(volatile uint16_t *)(emmc_regs + data_off);
				memcpy(data + read_words * unit, &value, sizeof(value));
			}
			read_words++;
			fifo--;
		}
		/* The downstream PIO handler acknowledges RXDR after each FIFO drain. */
		if (pending & INT_RXDR) {
			emmc_wr(EMMC_RINTSTS, INT_RXDR);
		}
		if (read_words == words &&
		    (pending & INT_DATA_OVER) && (pending & INT_CMD_DONE)) {
			break;
		}
		if (i == 3999999) {
			printf("A8 eMMC: CMD17 timeout rint=%x words=%u/%u tcbc=%u tbbc=%u\n",
			    pending, read_words, words,
			    emmc_rd(EMMC_TCBCNT), emmc_rd(EMMC_TBBCNT));
			error = emmc_probe_error(ETIMEDOUT, "eMMC CMD17 timeout");
			goto out;
		}
	}
	memcpy(sector, data, 512);
out:
	emmc_wr(EMMC_RINTSTS, 0xffffffffu);
	emmc_wr(EMMC_INTMASK, ints);
	/* Keep DMA disabled: this probe does not own the bootloader's descriptors. */
	return error;
}

static uint32_t
emmc_le32(const uint8_t *p)
{
	return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
	    (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint64_t
emmc_le64(const uint8_t *p)
{
	return emmc_le32(p) | (uint64_t)emmc_le32(p + 4) << 32;
}

static uint32_t
emmc_crc32(uint32_t crc, const uint8_t *data, size_t len)
{
	for (size_t i = 0; i < len; i++) {
		crc ^= data[i];
		for (unsigned bit = 0; bit < 8; bit++) {
			crc = (crc >> 1) ^ (0xedb88320u & -(crc & 1u));
		}
	}
	return crc;
}

#include "jackpotlte_ext4.h"
#include "jackpotlte_hfsx.h"

/*
 * Optional volatile sector store for the file-backed iOS root. The underlying
 * eMMC path is read-only in every mode. Allocate once before publishing the
 * device, never while holding the strategy mutex or servicing VM requests.
 * Entries use one-based links, with zero denoting an empty bucket.
 */
#define A8_RAM_SLOTS 32768u
#define A8_RAM_MAX_IO 65536u
struct a8_ram_store {
	uint32_t used;
	uint16_t head[A8_RAM_SLOTS];
	uint16_t next[A8_RAM_SLOTS];
	uint32_t key[A8_RAM_SLOTS];
	uint8_t data[A8_RAM_SLOTS][DEV_BSIZE];
};
static struct a8_ram_store *a8_ram;

static bool
a8_ram_enabled(void)
{
	return a8_file_active && a8_ram != NULL && !emmc_diag && !emmc_fixture;
}

static unsigned
a8_ram_hash(uint32_t sector)
{
	return (sector * 2654435761u) >> 17;
}

static uint8_t *
a8_ram_lookup(uint32_t sector)
{
	for (unsigned link = a8_ram->head[a8_ram_hash(sector)]; link; link = a8_ram->next[link - 1]) {
		if (a8_ram->key[link - 1] == sector) {
			return a8_ram->data[link - 1];
		}
	}
	return NULL;
}

/* Called with the strategy mutex held. All request offsets are aligned to
 * DEV_BSIZE, but the last sector can be short. Check space and obtain its
 * original contents before publishing any changes, including overwrites. */
static int
a8_ram_write(uint32_t sector, const uint8_t *src, uint32_t count)
{
	if (!a8_ram_enabled()) {
		return EROFS;
	}
	if (!count || count > A8_RAM_MAX_IO || sector >= A8_FILE_SECTORS ||
	    count > (uint64_t)(A8_FILE_SECTORS - sector) * DEV_BSIZE) {
		return EINVAL;
	}
	uint32_t n = (count + DEV_BSIZE - 1) / DEV_BSIZE;
	uint32_t needed = 0;
	for (uint32_t i = 0; i < n; i++) {
		if (a8_ram_lookup(sector + i) == NULL) {
			needed++;
		}
	}
	if (needed > A8_RAM_SLOTS - a8_ram->used) {
		return ENOSPC;
	}
	uint32_t tail = sector + n - 1;
	if (count % DEV_BSIZE && a8_ram_lookup(tail) == NULL) {
		int err = a8_file_read(tail, emmc_bounce);
		if (err) {
			return err;
		}
	}
	for (uint32_t i = 0; i < n; i++) {
		uint32_t key = sector + i;
		uint32_t len = MIN(count, DEV_BSIZE);
		uint8_t *dst = a8_ram_lookup(key);
		if (dst == NULL) {
			uint32_t slot = a8_ram->used++;
			unsigned hash = a8_ram_hash(key);
			a8_ram->key[slot] = key;
			a8_ram->next[slot] = a8_ram->head[hash];
			a8_ram->head[hash] = (uint16_t)(slot + 1);
			dst = a8_ram->data[slot];
			if (len < DEV_BSIZE) {
				memcpy(dst, emmc_bounce, DEV_BSIZE);
			}
		}
		memcpy(dst, src, len);
		src += len;
		count -= len;
	}
	return 0;
}

/* BOOT bytes [16,24) MiB. The loader ignores the disk after the ADT.
 * Check both headers before exposing the range to the filesystem. */
#define A8_ROOT_START (16u * 1024u * 1024u / DEV_BSIZE)
#define A8_ROOT_COUNT (8u * 1024u * 1024u / DEV_BSIZE)
static int
emmc_check_fixture(uint64_t first)
{
	uint8_t primary[512], alternate[512];
	int error = emmc_read_sector((uint32_t)(first + 2), primary);
	if (!error) {
		error = emmc_read_sector((uint32_t)(first + A8_ROOT_COUNT - 2), alternate);
	}
	if (error) {
		return error;
	}
	/* HX, version 5, clean unjournaled fixture, 4096 x 2048 bytes.
	 * The private test disk has three files and five directories. */
	static const uint8_t signature[] = { 'H', 'X', 0, 5, 0x80, 0, 1, 0 };
	static const uint8_t geometry[] = {
		0, 0, 0, 3, 0, 0, 0, 5, 0, 0, 0x10, 0, 0, 0, 8, 0
	};
	if (memcmp(primary, alternate, sizeof(primary)) ||
	    memcmp(primary, signature, sizeof(signature)) ||
	    memcmp(primary + 32, geometry, sizeof(geometry))) {
		return EINVAL;
	}
	return 0;
}

static int
emmc_find_partition_mode(const char *want, bool catalog)
{
	uint8_t hdr[512], entry[512];
	uint64_t match_lba = 0, match_count = 0;
	bool fixture = want && !emmc_diag && !strcmp(want, "A8HFSX");
	bool file = want && !emmc_diag && !strcmp(want, "A8FILE");
	const char *label = fixture ? "BOOT" : file ? "USERDATA" : want;
	if (emmc_ready || !want || (catalog && !file) || (!fixture && !file && (emmc_diag ? strcmp(want, "BOOT") :
	    (strcmp(want, "SYSTEM") && strcmp(want, "USERDATA"))))) {
		return EINVAL;
	}
	int error = emmc_read_sector(1, hdr);
	if (error) {
		return error;
	}
	uint32_t header_size = emmc_le32(hdr + 12);
	if (memcmp(hdr, "EFI PART", 8) ||
	    (header_size != 92 && header_size != 512) ||
	    emmc_le64(hdr + 24) != 1) {
		printf("A8 eMMC: invalid GPT header\n");
		return emmc_probe_error(ENXIO, "GPT header invalid");
	}
	uint32_t expected_header_crc = emmc_le32(hdr + 16);
	memset(hdr + 16, 0, 4);
	if ((emmc_crc32(~0u, hdr, header_size) ^ ~0u) != expected_header_crc) {
		printf("A8 eMMC: GPT header CRC mismatch\n");
		return emmc_probe_error(EIO, "GPT header CRC mismatch");
	}
	uint64_t first_usable = emmc_le64(hdr + 40);
	uint64_t last_usable = emmc_le64(hdr + 48);
	uint64_t entry_lba = emmc_le64(hdr + 72);
	uint32_t nentries = emmc_le32(hdr + 80);
	uint32_t entry_size = emmc_le32(hdr + 84);
	if (entry_lba < 2 || entry_lba > 1024 || nentries == 0 ||
	    nentries > 128 || (nentries & 3u) || entry_size != 128 ||
	    first_usable < entry_lba + nentries / 4 ||
	    first_usable > last_usable || last_usable > UINT32_MAX) {
		printf("A8 eMMC: unsupported GPT layout\n");
		return emmc_probe_error(ENXIO, "GPT layout unsupported");
	}
	if (emmc_diag) {
		sweet_early_mark(263, "GPT header CRC OK, reading entries");
	}
	uint32_t crc = ~0u;
	for (uint32_t s = 0; s < nentries / 4; s++) {
		error = emmc_read_sector((uint32_t)entry_lba + s, entry);
		if (error) {
			return error;
		}
		crc = emmc_crc32(crc, entry, 512);
		for (uint32_t j = 0; j < 4; j++) {
			const uint8_t *p = entry + j * 128;
			if (!emmc_le64(p) && !emmc_le64(p + 8)) {
				continue; /* Unused entry, irrespective of stale name. */
			}
			bool match = true;
			for (unsigned k = 0; k <= strlen(label); k++) {
				if (p[56 + k * 2] != (uint8_t)label[k] ||
				    p[57 + k * 2] != 0) {
					match = false;
					break;
				}
			}
			if (match) {
				if (file && s * 4 + j != 24) {
					return EINVAL; /* USERDATA must be mmcblk0p25 */
				}
				if (fixture && s * 4 + j != 11) {
					return EINVAL; /* BOOT must be mmcblk0p12 */
				}
				uint64_t first = emmc_le64(p + 32);
				uint64_t last = emmc_le64(p + 40);
				if (match_count || first < first_usable || last > last_usable ||
				    first > last) {
					return emmc_probe_error(EINVAL, match_count ?
					    "GPT duplicate BOOT" : "GPT BOOT range invalid");
				}
				match_lba = first;
				match_count = last - first + 1;
			}
		}
	}
	if ((crc ^ ~0u) != emmc_le32(hdr + 88)) {
		printf("A8 eMMC: GPT entries CRC mismatch\n");
		return emmc_probe_error(EIO, "GPT entries CRC mismatch");
	}
	if (!match_count || ((emmc_diag || fixture) && match_count != 65536)) {
		printf("A8 eMMC: missing or unexpected %s partition\n", want);
		return emmc_probe_error(ENXIO, match_count ?
		    "GPT BOOT size mismatch" : "GPT BOOT missing");
	}
	if (fixture) {
		sweet_early_mark(273, "v41 BOOT GPT OK, checking HFSX headers");
		match_lba += A8_ROOT_START;
		error = emmc_check_fixture(match_lba);
		if (error) {
			sweet_early_mark(274, error == EINVAL ?
			    "HFSX slice header mismatch" : "HFSX header read failed");
			return error;
		}
		match_count = A8_ROOT_COUNT;
		sweet_early_mark(274, "HFSX primary and alternate headers OK");
	}
	if (file) {
		if (catalog && (match_lba != 8480768u || match_count != 52576256u)) {
			return EINVAL;
		}
		error = a8_file_prepare(match_lba, match_count);
		if (error) {
			return error;
		}
		if (catalog) {
			/* No registration or device state publication for USERDATA. */
			return a8_hx_probe();
		}
		match_count = A8_FILE_SECTORS;
	}
	a8_file_active = file;
	/* Publish only after validating the complete array and any slice. */
	strlcpy(emmc_partition_name, want, sizeof(emmc_partition_name));
	emmc_first_lba = match_lba;
	emmc_nsectors = emmc_diag ? 4096 / DEV_BSIZE : match_count;
	emmc_fixture = fixture;
	printf("A8 eMMC: GPT %s first=%llu sectors=%llu read-only\n",
	    emmc_partition_name, emmc_first_lba, emmc_nsectors);
	return 0;
}

static int
emmc_find_partition(const char *want)
{
	return emmc_find_partition_mode(want, false);
}

static int
emmc_scan_gpt(void)
{
	char want[sizeof(emmc_partition_name)] = "SYSTEM";
	(void)PE_parse_boot_argn("emmcpart", want, sizeof(want));
	want[sizeof(want) - 1] = '\0';
	if (!strcmp(want, "A8HFSX") || !strcmp(want, "A8FILE")) {
		return EINVAL; /* Only the explicit root path may select this. */
	}
	return emmc_find_partition(want);
}

static int
emmc_map_host(void)
{
	DTEntry node;
	uintptr_t const *reg = NULL;
	unsigned int size = 0;
	if (emmc_regs) {
		return 0;
	}
	if (SecureDTLookupEntry(NULL, "/jackpotlte-emmc", &node) != kSuccess ||
	    SecureDTGetProperty(node, "reg", (void const **)&reg, &size) != kSuccess ||
	    size != 2 * sizeof(uintptr_t) || reg[0] != 0x13500000u || reg[1] != 0x2000u) {
		printf("A8 eMMC: missing or unexpected ADT register window\n");
		return ENXIO;
	}
	emmc_regs = ml_io_map(reg[0], reg[1]);
	if (!emmc_regs) {
		printf("A8 eMMC: MMIO map failed\n");
		return ENOMEM;
	}
	printf("A8 eMMC: host ctrl=%x status=%x clk=%x hcon=%x\n",
	    emmc_rd(EMMC_CTRL), emmc_rd(EMMC_STATUS),
	    emmc_rd(EMMC_CLKENA), emmc_rd(EMMC_HCON));
	return 0;
}

void
jackpotlte_emmc_probe(void)
{
	uint32_t requested = 0;
	if (!PE_parse_boot_argn("emmcprobe", &requested, sizeof(requested)) ||
	    (requested != 2 && requested != 3)) {
		return;
	}
	if (emmc_ready || emmc_diag || a8_file_active) {
		return;
	}
	if (requested == 3) {
		char rd[16] = { 0 }, part[16] = { 0 };
		emmc_diag = true;
		if (!PE_parse_boot_argn("rd", rd, sizeof(rd)) || strcmp(rd, "md0") ||
		    !PE_parse_boot_argn("emmcpart", part, sizeof(part)) || strcmp(part, "BOOT")) {
			emmc_probe_stage = 266;
			emmc_probe_detail = "v39 requires md0 and BOOT";
			jackpotlte_emmc_report_probe();
			return;
		}
		sweet_early_mark(261, "v39 mapping eMMC host");
	}
	int error = emmc_map_host();
	if (!error) {
		if (emmc_diag) {
			uint32_t catalog = 0;
			if (PE_parse_boot_argn("a8catalog", &catalog, sizeof(catalog)) && catalog == 1) {
				sweet_early_mark(314, "v46 checking 20H392 via ext4");
				emmc_diag = false;
				int result = emmc_find_partition_mode("A8FILE", true);
				if (result) {
					a8_nruns = 0;
				}
				emmc_diag = true;
				emmc_catalog_stage = result ? 321 : 320;
				jackpotlte_emmc_report_probe();
			}
			sweet_early_mark(262, "eMMC reading GPT header");
		}
		error = emmc_scan_gpt();
	}
	if (error) {
		printf("A8 eMMC: read-only GPT scan failed (%d)\n", error);
		if (emmc_diag) {
			if (!emmc_probe_detail) {
				emmc_probe_detail = error == EBUSY ? "eMMC busy" :
				    !emmc_regs ? "eMMC host mapping failed" : "eMMC GPT probe failed";
			}
			emmc_probe_stage = 266;
		}
	} else if (emmc_diag) {
		sweet_early_mark(264, "GPT entries CRC OK, BOOT 32 MiB");
		error = jackpotlte_emmc_register();
		emmc_probe_detail = error ?
		    "eMMC devfs registration failed" : "BOOT 4K read-only node ready";
		emmc_probe_stage = error ? 266 : 265;
	}
	if (error && emmc_diag) {
		a8_nruns = 0;
	}
	jackpotlte_emmc_report_probe();
}

static int
jackpotlte_emmc_open(__unused dev_t dev, int flags, __unused int devtype,
    __unused struct proc *p)
{
	if (!emmc_ready) {
		return ENXIO;
	}
	return (flags & FWRITE) && !a8_ram_enabled() ? EROFS : 0;
}

static int
jackpotlte_emmc_close(__unused dev_t dev, __unused int flags,
    __unused int devtype, __unused struct proc *p)
{
	return 0;
}

static void
jackpotlte_emmc_strategy(buf_t bp)
{
	int error = 0;
	caddr_t vaddr = NULL;
	uint32_t count = buf_count(bp);
	uint64_t part_bytes = emmc_nsectors * DEV_BSIZE;
	bool rd = (buf_flags(bp) & B_READ) != 0;
	bool first = false;
	uint64_t off = 0;

	buf_setresid(bp, count);
	if (!emmc_ready) {
		error = ENXIO;
		goto done;
	}
	if (!rd && !a8_ram_enabled()) {
		error = EROFS;
		goto done;
	}
	if (buf_blkno(bp) < 0 || (uint64_t)buf_blkno(bp) > part_bytes / emmc_secsize) {
		error = EINVAL;
		goto done;
	}
	off = (uint64_t)buf_blkno(bp) * emmc_secsize;
	if (off > part_bytes || count > part_bytes - off) {
		error = EINVAL;
		goto done;
	}
	if (count == 0) {
		goto done;
	}
	if (buf_map(bp, &vaddr)) {
		error = EIO;
		goto done;
	}

	if (emmc_diag) {
		sweet_early_mark(267, "eMMC BOOT strategy read entered");
	}
	lck_mtx_lock(&jackpotlte_emmc_lock);
	if (!rd) {
		bool initial = a8_ram->used == 0;
		error = a8_ram_write((uint32_t)(off / DEV_BSIZE), (const uint8_t *)vaddr, count);
		if (!error) {
			buf_setresid(bp, 0);
			if (initial) {
				sweet_early_mark(306, "first iOS root write held in RAM");
			}
		}
		lck_mtx_unlock(&jackpotlte_emmc_lock);
		buf_unmap(bp);
		goto done;
	}
	if ((emmc_fixture || a8_file_active) && !emmc_first_read) {
		first = true;
		emmc_first_read = true;
		sweet_early_mark(277, "first eMMC root strategy read");
	}
	for (uint32_t done_bytes = 0; done_bytes < count;) {
		uint64_t pos = off + done_bytes;
		uint32_t skip = (uint32_t)(pos % DEV_BSIZE);
		uint32_t want = MIN(count - done_bytes, DEV_BSIZE - skip);
		const uint8_t *src = a8_ram_enabled() ? a8_ram_lookup((uint32_t)(pos / DEV_BSIZE)) : NULL;
		if (src == NULL) {
			error = a8_file_active ? a8_file_read(pos / DEV_BSIZE, emmc_bounce) :
			    emmc_read_sector((uint32_t)(emmc_first_lba + pos / DEV_BSIZE), emmc_bounce);
			if (error) {
				break;
			}
			src = emmc_bounce;
		}
		memcpy(vaddr + done_bytes, src + skip, want);
		done_bytes += want;
		buf_setresid(bp, count - done_bytes);
	}
	lck_mtx_unlock(&jackpotlte_emmc_lock);
	buf_unmap(bp);

done:
	if (emmc_diag) {
		sweet_early_mark(268, error ? "BOOT block read failed" : "BOOT block read returned");
	}
	if (first) {
		sweet_early_mark(278, error ? "first root read failed" : "first root read OK");
	}
	if (error && !rd && a8_ram_enabled()) {
		sweet_early_mark(307, error == ENOSPC ? "iOS RAM overlay full" :
		    error == EINVAL ? "invalid RAM write range" : "RAM write failed");
	} else if (error && (emmc_fixture || a8_file_active)) {
		sweet_early_mark(279, error == EROFS ? "root write refused" :
		    error == EINVAL ? "root read outside slice" : "root I/O failed");
	}
	if (error) {
		buf_seterror(bp, error);
	}
	buf_biodone(bp);
}

static int
jackpotlte_emmc_ioctl(__unused dev_t dev, u_long cmd, caddr_t data,
    __unused int flag, __unused struct proc *p, int is_char)
{
	uint32_t *f = (uint32_t *)data;
	uint64_t *o = (uint64_t *)data;

	switch (cmd) {
	case DKIOCGETBLOCKSIZE:
		*f = emmc_secsize;
		return 0;
	case DKIOCSETBLOCKSIZE:
		if (is_char) {
			return ENODEV;
		}
		/* spec_open sets 512, asks for the count, then restores 512. */
		if (emmc_diag) {
			return *f == DEV_BSIZE ? 0 : EINVAL;
		}
		if (*f < DEV_BSIZE || *f > 4096 || (*f & (*f - 1))) {
			return EINVAL;
		}
		emmc_secsize = *f;
		return 0;
	case DKIOCGETPHYSICALBLOCKSIZE:
		*f = DEV_BSIZE;
		return 0;
	case DKIOCGETBLOCKCOUNT:
		*o = emmc_nsectors * DEV_BSIZE / emmc_secsize;
		return 0;
	case DKIOCISWRITABLE:
		*f = a8_ram_enabled() ? 1 : 0;
		return 0;
	case DKIOCGETFEATURES:
	case DKIOCISVIRTUAL:
	case DKIOCGETBSDUNIT:
		*f = 0;
		return 0;
	case DKIOCGETCOMMANDPOOLSIZE:
	case DKIOCISSOLIDSTATE:
		*f = 1;
		return 0;
	case DKIOCGETTHROTTLEMASK:
	case DKIOCGETMINSEGMENTALIGNMENTBYTECOUNT:
		*o = 1;
		return 0;
	case DKIOCSYNCHRONIZE:
	case DKIOCSYNCHRONIZECACHE:
		return 0;
	case DKIOCGETMAXBLOCKCOUNTREAD:
		*o = emmc_diag ? 1 : 65536 / emmc_secsize;
		return 0;
	case DKIOCGETMAXBYTECOUNTREAD:
	case DKIOCGETMAXSEGMENTBYTECOUNTREAD:
		*o = emmc_diag ? DEV_BSIZE : 65536;
		return 0;
	case DKIOCGETMAXBLOCKCOUNTWRITE:
		*o = a8_ram_enabled() ? A8_RAM_MAX_IO / emmc_secsize : 0;
		return 0;
	case DKIOCGETMAXBYTECOUNTWRITE:
	case DKIOCGETMAXSEGMENTBYTECOUNTWRITE:
		*o = a8_ram_enabled() ? A8_RAM_MAX_IO : 0;
		return 0;
	case DKIOCGETMAXSEGMENTCOUNTWRITE:
		*o = a8_ram_enabled() ? 16 : 0;
		return 0;
	case DKIOCGETMAXSEGMENTCOUNTREAD:
		*o = emmc_diag ? 1 : 16;
		return 0;
	default:
		return ENOTTY;
	}
}

static int
jackpotlte_emmc_bioctl(dev_t dev, u_long cmd, caddr_t data, int flag,
    struct proc *p)
{
	return jackpotlte_emmc_ioctl(dev, cmd, data, flag, p, 0);
}

static int
jackpotlte_emmc_cioctl(dev_t dev, u_long cmd, caddr_t data, int flag,
    struct proc *p)
{
	return jackpotlte_emmc_ioctl(dev, cmd, data, flag, p, 1);
}

static int
jackpotlte_emmc_psize(__unused dev_t dev)
{
	return emmc_ready ? (int)MIN(emmc_nsectors * DEV_BSIZE / emmc_secsize,
	    INT_MAX) : -1;
}

static int
jackpotlte_emmc_read(dev_t dev, struct uio *uio, __unused int ioflag)
{
	return physio(jackpotlte_emmc_strategy, NULL, dev, B_READ, minphys, uio,
	    (int)emmc_secsize);
}

static int
jackpotlte_emmc_write(__unused dev_t dev, __unused struct uio *uio,
    __unused int ioflag)
{
	return EROFS;
}

static const struct bdevsw jackpotlte_emmc_bdevsw = {
	.d_open = jackpotlte_emmc_open,
	.d_close = jackpotlte_emmc_close,
	.d_strategy = jackpotlte_emmc_strategy,
	.d_ioctl = jackpotlte_emmc_bioctl,
	.d_dump = eno_dump,
	.d_psize = jackpotlte_emmc_psize,
	.d_type = D_DISK,
};

static const struct cdevsw jackpotlte_emmc_cdevsw = {
	.d_open = jackpotlte_emmc_open,
	.d_close = jackpotlte_emmc_close,
	.d_read = jackpotlte_emmc_read,
	.d_write = jackpotlte_emmc_write,
	.d_ioctl = jackpotlte_emmc_cioctl,
	.d_stop = eno_stop,
	.d_reset = eno_reset,
	.d_ttys = NULL,
	.d_select = eno_select,
	.d_mmap = eno_mmap,
	.d_strategy = eno_strat,
	.d_reserved_1 = eno_getc,
	.d_reserved_2 = eno_putc,
	.d_type = D_DISK,
};

static int
jackpotlte_emmc_register(void)
{
	void *block_node, *char_node;
	int bmajor, cmajor;
	if (emmc_ready) {
		return 0;
	}
	bmajor = bdevsw_add(-1, &jackpotlte_emmc_bdevsw);
	if (bmajor < 0) {
		return ENXIO;
	}
	emmc_bdev = makedev(bmajor, 0);
	block_node = devfs_make_node(emmc_bdev, DEVFS_BLOCK, UID_ROOT, GID_OPERATOR,
	    a8_ram_enabled() ? 0600 : (emmc_diag || emmc_fixture || a8_file_active) ? 0400 : 0440,
	    "emmcroot0");
	if (block_node == NULL) {
		bdevsw_remove(bmajor, &jackpotlte_emmc_bdevsw);
		return ENOMEM;
	}
	if (emmc_diag || emmc_fixture || a8_file_active) {
		emmc_ready = true;
		return 0;
	}
	cmajor = cdevsw_add_with_bdev(-1, &jackpotlte_emmc_cdevsw, bmajor);
	if (cmajor < 0) {
		devfs_remove(block_node);
		bdevsw_remove(bmajor, &jackpotlte_emmc_bdevsw);
		return ENXIO;
	}
	char_node = devfs_make_node(makedev(cmajor, 0), DEVFS_CHAR, UID_ROOT,
	    GID_OPERATOR, 0440, "remmcroot0");
	if (char_node == NULL) {
		devfs_remove(block_node);
		cdevsw_remove(cmajor, &jackpotlte_emmc_cdevsw);
		bdevsw_remove(bmajor, &jackpotlte_emmc_bdevsw);
		return ENOMEM;
	}
	emmc_ready = true;
	printf("A8 eMMC: /dev/emmcroot0 ready, GPT %s read-only\n",
	    emmc_partition_name);
	return 0;
}

int
jackpotlte_emmc_rootdev(dev_t *dev, int mode)
{
	int error;
	char want[sizeof(emmc_partition_name)] = "USERDATA";
	if (mode == 2) {
		strlcpy(want, "A8FILE", sizeof(want));
		sweet_early_mark(291, "v42 locating USERDATA image");
	} else if (mode == 1) {
		strlcpy(want, "A8HFSX", sizeof(want));
	} else {
		(void)PE_parse_boot_argn("emmcroot", want, sizeof(want));
		want[sizeof(want) - 1] = '\0';
		if (mode || !strcmp(want, "A8HFSX") || !strcmp(want, "A8FILE")) {
			return EINVAL;
		}
	}
	if (emmc_diag || (emmc_ready && strcmp(want, emmc_partition_name))) {
		return EINVAL;
	}
	if (!strcmp(want, "A8HFSX")) {
		sweet_early_mark(272, "v41 locating read-only BOOT slice");
	}
	if (!emmc_regs) {
		error = emmc_map_host();
		if (error) {
			return error;
		}
	}
	if (!emmc_ready) {
		error = emmc_find_partition(want);
		if (error) {
			return error;
		}
	}
	if (!emmc_ready && mode == 2 && a8_file_active) {
		uint32_t ram = 0;
		if (PE_parse_boot_argn("a8ram", &ram, sizeof(ram)) && ram == 1) {
			a8_ram = kalloc_data(sizeof(*a8_ram), Z_NOPAGEWAIT | Z_ZERO);
			if (!a8_ram) {
				sweet_early_mark(305, "v43 RAM overlay allocation failed");
				return ENOMEM;
			}
			sweet_early_mark(305, "v43 RAM overlay 16 MiB ready");
		}
	}
	error = jackpotlte_emmc_register();
	if (error) {
		if (a8_ram != NULL) {
			kfree_data(a8_ram, sizeof(*a8_ram));
			a8_ram = NULL;
		}
		return error;
	}
	*dev = emmc_bdev;
	if (a8_file_active) {
		sweet_early_mark(296, a8_ram_enabled() ? "v43 volatile iOS root selected" :
		    "v42 read-only iOS image selected");
	}
	if (emmc_fixture) {
		emmc_probe_stage = 275;
		emmc_probe_detail = "v41 eMMC HFSX 8 MiB root selected";
		jackpotlte_emmc_report_probe();
	}
	return 0;
}

/* Only the startup filesystem supplies pinned 20H392 file forks.
 * This storage read shares the sector buffer and controller mutex. */
int jackpotlte_cache_read(const uint8_t *, uint32_t, uint8_t *);

int
jackpotlte_cache_read(const uint8_t *fork, uint32_t pos, uint8_t *dst)
{
	size_t done = 0;
	if (!emmc_diag || !emmc_ready || emmc_catalog_stage != 320 || !a8_nruns ||
	    pos % 16384 || a8_be32(fork) || pos >= a8_be32(fork + 4)) {
		return EIO;
	}
	lck_mtx_lock(&jackpotlte_emmc_lock);
	int err = a8_hx_read(fork, pos, dst, 16384, &done);
	lck_mtx_unlock(&jackpotlte_emmc_lock);
	return !err && done == 16384 ? 0 : EIO;
}

#include "jackpotlte_vnode.h"
#endif /* ARM64_BOARD_CONFIG_A5XELTE */
