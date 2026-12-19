/*
 * First userspace program for Galaxy A8 XNU bring-up. This static PID 1
 * keeps the diagnostic console heartbeat. The md0 build checks a BOOT
 * read. The eMMC root build reopens PID 1 through VFS and compares it
 * with the running text page.
 *
 * tools/mkinit.py wraps this position-independent __text as a static Mach-O.
 * Keep all references PC-relative and avoid relocations or writable globals.
 * Raw XNU syscalls: number in x16, svc #0x80, carry set on error.
 */
#define SYS_exit	1
#define SYS_fork	2
#define SYS_read	3
#define SYS_wait4	7
#define SYS_execve	59
#define SYS_write	4
#define SYS_open	5
#define SYS_close	6
#define SYS_getpid	20
#define SYS_access	33
#define F_OK		0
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

	/* Keep the baseline heartbeat even if the block device stalls. */
	mov	x21, #1
#ifdef A8_EMMC_ROOT
	mov	x24, #0			/* child PID, zero when idle */
	mov	x25, #0			/* both filesystem tests must pass */
#endif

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
#ifdef A8_EMMC_ROOT
	cbnz	x24, poll_child
#endif
	cbz	x21, tick
	mov	x21, #0
	bl	case_test
	bl	emmc_read_test
#ifdef A8_EMMC_ROOT
	cmp	x25, #3
	b.ne	tick
	/* Keep the static PID 1 alive. A child can fail to exec or exit
	 * without taking the parent down. Darwin fork sets x1 in the child. */
	mov	x16, #SYS_fork
	svc	#0x80
	b.cs	fork_failed
	cbnz	x1, exec_child
	mov	x24, x0
	adr	x1, fork_ok
	adr	x2, fork_error
	b	report_child
exec_child:
	adr	x0, child_path
	sub	sp, sp, #32
	stp	x0, xzr, [sp]
	str	xzr, [sp, #16]
	mov	x1, sp
	add	x2, sp, #16
	mov	x16, #SYS_execve
	svc	#0x80
	/* An exec error returns here. The kernel logs the errno category. */
	mov	x0, #127
	mov	x16, #SYS_exit
	svc	#0x80
	b	hang
fork_failed:
	adr	x1, fork_error
	adr	x2, wait_error
	b	report_child
poll_child:
	/* One WNOHANG poll per heartbeat until the child is reaped. */
	sub	sp, sp, #16
	str	xzr, [sp]
	mov	x0, x24
	mov	x1, sp
	mov	x2, #1
	mov	x3, #0
	mov	x16, #SYS_wait4
	svc	#0x80
	ldr	w9, [sp]
	add	sp, sp, #16
	b.cs	wait_failed
	cbz	x0, tick
	mov	x24, #0
	tst	w9, #0x7f
	b.ne	child_signal
	adr	x1, child_exit
	adr	x2, child_killed
	b	report_child
child_signal:
	adr	x1, child_killed
	adr	x2, child_end
	b	report_child
wait_failed:
	cmp	x0, #4			/* EINTR */
	b.eq	tick
	mov	x24, #0
	adr	x1, wait_error
	adr	x2, child_exit
report_child:
	sub	x2, x2, x1
	bl	write_console
#endif
	b	tick

/* MockFS supports name lookup but registers err_open and err_close.
 * Check existence there. Keep the HFSX open/close test unchanged.
 * Only ENOENT for the case variant counts as a pass. */
case_test:
	adr	x0, init_path
#ifdef A8_MOCKFS
	mov	x1, #F_OK
	mov	x16, #SYS_access
	svc	#0x80
	b.cs	case_exact_fail
	adr	x0, variant_path
	mov	x1, #F_OK
	mov	x16, #SYS_access
	svc	#0x80
#else
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	case_exact_fail
	mov	x16, #SYS_close
	svc	#0x80
	b.cs	case_io_fail
	adr	x0, variant_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
#endif
	b.cc	case_folded
	cmp	x0, #2			/* ENOENT */
	b.ne	case_io_fail
#ifdef A8_EMMC_ROOT
	orr	x25, x25, #1
#endif
	adr	x1, case_pass
	adr	x2, case_alias
	b	case_report
case_folded:
#ifndef A8_MOCKFS
	mov	x16, #SYS_close
	svc	#0x80
#endif
	adr	x1, case_alias
	adr	x2, case_missing
	b	case_report
case_exact_fail:
	adr	x1, case_missing
	adr	x2, case_error
	b	case_report
case_io_fail:
	adr	x1, case_error
	adr	x2, case_end
case_report:
	sub	x2, x2, x1
	b	write_console

/* Check the bytes delivered to userspace, not just a successful syscall.
 * Tail-branch to write_console so its ret uses the caller's link register. */
emmc_read_test:
#ifdef A8_EMMC_ROOT
	adr	x0, init_path
#else
	adr	x0, emmc_path
#endif
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	emmc_open_fail
	mov	x20, x0

	sub	sp, sp, #4096
	mov	x0, x20
	mov	x1, sp
	mov	x2, #4096
	mov	x16, #SYS_read
	svc	#0x80
	b.cs	emmc_read_fail
	cmp	x0, #4096
	b.ne	emmc_read_fail

#ifdef A8_EMMC_ROOT
	/* mkinit.py places the entry at byte 0x400 of the first 4K page. */
	adr	x9, emmc_read_test
	and	x9, x9, #~4095
	mov	x10, sp
	mov	x11, #256
compare_text:
	ldp	x12, x13, [x9], #16
	ldp	x14, x15, [x10], #16
	cmp	x12, x14
	ccmp	x13, x15, #0, eq
	b.ne	emmc_mismatch
	subs	x11, x11, #1
	b.ne	compare_text
	orr	x25, x25, #2
#else
	/* Android boot v0 magic, page size, padded A530N board and ARM64 shim. */
	adr	x9, expected_header
	ldr	x10, [x9]
	ldr	x11, [sp]
	cmp	x10, x11
	b.ne	emmc_mismatch
	ldr	w10, [sp, #36]
	cmp	w10, #2048
	b.ne	emmc_mismatch
	ldp	x10, x11, [x9, #8]
	ldp	x12, x13, [sp, #48]
	cmp	x10, x12
	ccmp	x11, x13, #0, eq
	b.ne	emmc_mismatch
	ldr	w10, [x9, #24]
	ldr	w11, [sp, #2104]
	cmp	w10, w11
	b.ne	emmc_mismatch
#endif
	adr	x1, emmc_pass
	adr	x2, emmc_read_error
	b	emmc_close
emmc_read_fail:
	adr	x1, emmc_read_error
	adr	x2, emmc_wrong_data
	b	emmc_close
emmc_mismatch:
	adr	x1, emmc_wrong_data
	adr	x2, emmc_open_error
emmc_close:
	add	sp, sp, #4096
	mov	x22, x1
	sub	x23, x2, x1
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	mov	x1, x22
	mov	x2, x23
	b	write_console

emmc_open_fail:
	adr	x1, emmc_open_error
	adr	x2, emmc_end
	sub	x2, x2, x1
	b	write_console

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
#ifndef A8_EMMC_ROOT
expected_header:
	.ascii	"ANDROID!SRPQH21B008KU\0\0\0ARMd"
#endif
console_path:
	.asciz	"/dev/console"
#ifndef A8_EMMC_ROOT
emmc_path:
	.asciz	"/dev/emmcroot0"
#endif
hello:
	.ascii	"\n*** A530N XNU diagnostic PID 1 running (pid "
hello_end:
	.ascii	") ***\n"
alive:
	.ascii	"A530N PID 1: heartbeat\n"
alive_end:
#ifdef A8_EMMC_ROOT
emmc_pass:
	.ascii	"A8 VFS TEXT 4K PASS\n"
emmc_read_error:
	.ascii	"A8 VFS READ FAIL\n"
emmc_wrong_data:
	.ascii	"A8 VFS DATA MISMATCH\n"
emmc_open_error:
	.ascii	"A8 VFS OPEN FAIL\n"
#else
emmc_pass:
	.ascii	"A8 eMMC BOOT 4K PASS\n"
emmc_read_error:
	.ascii	"A8 eMMC READ FAIL\n"
emmc_wrong_data:
	.ascii	"A8 eMMC DATA MISMATCH\n"
emmc_open_error:
	.ascii	"A8 eMMC OPEN FAIL\n"
#endif
emmc_end:
init_path:
	.asciz	"/sbin/launchd"
variant_path:
	.asciz	"/sbin/Launchd"
case_pass:
#ifdef A8_MOCKFS
	.ascii	"A8 MD0 CASE PASS\n"
case_alias:
	.ascii	"A8 MD0 CASE FAIL\n"
case_missing:
	.ascii	"A8 MD0 CASE FAIL\n"
case_error:
	.ascii	"A8 MD0 CASE FAIL\n"
#else
	.ascii	"A8 HFSX CASE PASS\n"
case_alias:
	.ascii	"A8 HFSX CASE FOLDED\n"
case_missing:
	.ascii	"A8 HFSX EXACT FAIL\n"
case_error:
	.ascii	"A8 HFSX LOOKUP ERROR\n"
#endif
case_end:
#ifdef A8_EMMC_ROOT
child_path:
	.asciz	"/sbin/a8launchd"
fork_ok:
	.ascii	"A8 CHILD FORK OK\n"
fork_error:
	.ascii	"A8 CHILD FORK FAIL\n"
wait_error:
	.ascii	"A8 CHILD WAIT FAIL\n"
child_exit:
	.ascii	"A8 CHILD EXITED\n"
child_killed:
	.ascii	"A8 CHILD SIGNAL\n"
child_end:
#endif
