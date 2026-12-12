/*
 * First userspace program for Galaxy A8 XNU bring-up. This static PID 1
 * keeps the diagnostic console heartbeat and optionally verifies one
 * read-only block-device read from the A8 eMMC provider.
 *
 * tools/mkinit.py wraps this position-independent __text as a static Mach-O.
 * Keep all references PC-relative and avoid relocations or writable globals.
 * Raw XNU syscalls: number in x16, svc #0x80, carry set on error.
 */
#define SYS_read	3
#define SYS_write	4
#define SYS_open	5
#define SYS_close	6
#define SYS_getpid	20
#define SYS_select	93
#define O_RDONLY	0
#define O_RDWR		2

	.text
	.globl	_start
	.p2align 2
_start:
	/* Align the kernel-provided initial stack before using it as a buffer. */
	mov	x9, sp
	and	x9, x9, #~15
	mov	sp, x9

	adr	x0, console_path
	mov	x1, #O_RDWR
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	hang
	mov	x19, x0

	adr	x1, hello
	adr	x2, hello_end
	sub	x2, x2, x1
	bl	write_console

	mov	x16, #SYS_getpid
	svc	#0x80
	add	w0, w0, #'0'
	sub	sp, sp, #16
	strb	w0, [sp]
	mov	x1, sp
	mov	x2, #1
	bl	write_console
	add	sp, sp, #16

	adr	x1, hello_end
	adr	x2, alive
	sub	x2, x2, x1
	bl	write_console

	bl	emmc_read_test

tick:
	/* select(0, NULL, NULL, NULL, &5s) as a portable sleep. */
	mov	x0, #0
	mov	x1, #0
	mov	x2, #0
	mov	x3, #0
	adr	x4, five_sec
	mov	x16, #SYS_select
	svc	#0x80

	adr	x1, alive
	adr	x2, alive_end
	sub	x2, x2, x1
	bl	write_console
	b	tick

/* Try exactly one 512-byte read from the selected read-only GPT partition. */
emmc_read_test:
	adr	x0, emmc_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	emmc_fail
	mov	x20, x0

	sub	sp, sp, #512
	mov	x0, x20
	mov	x1, sp
	mov	x2, #512
	mov	x16, #SYS_read
	svc	#0x80
	add	sp, sp, #512
	b.cs	emmc_close_fail
	cmp	x0, #512
	b.ne	emmc_close_fail

	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	adr	x1, emmc_pass
	adr	x2, emmc_pass_end
	sub	x2, x2, x1
	bl	write_console
	ret

emmc_close_fail:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
emmc_fail:
	adr	x1, emmc_failure
	adr	x2, emmc_failure_end
	sub	x2, x2, x1
	bl	write_console
	ret

/* write(x19, x1, x2) */
write_console:
	mov	x0, x19
	mov	x16, #SYS_write
	svc	#0x80
	ret

hang:
	b	hang

	.p2align 3
five_sec:
	.quad	5
	.quad	0
console_path:
	.asciz	"/dev/console"
emmc_path:
	.asciz	"/dev/emmcroot0"
hello:
	.ascii	"\n*** A530N XNU diagnostic PID 1 running (pid "
hello_end:
	.ascii	") ***\n"
alive:
	.ascii	"A530N PID 1: heartbeat\n"
alive_end:
emmc_pass:
	.ascii	"A8 eMMC block read: PASS (512 bytes, read-only)\n"
emmc_pass_end:
emmc_failure:
	.ascii	"A8 eMMC block read: FAIL (provider missing or read error)\n"
emmc_failure_end:
