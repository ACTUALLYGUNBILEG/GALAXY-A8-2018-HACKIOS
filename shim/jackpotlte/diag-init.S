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
#define SYS_pread	153
#define SYS_munmap	73
#define SYS_mmap	197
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
#ifdef A8_MOCKFS
	bl	ios_test
#endif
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

#ifdef A8_MOCKFS
/* Read both complete files, checking size, EOF and a reference CRC. For
 * dyld independently fault the read-only mapping and compare every byte.
 * This is a leaf of _start apart from console writes. Preserve x19, x21.
 * x20 fd, x22 map, x23 offset, x24 size, w25 CRC, w26 reference,
 * x27 report string, x28 buffer. */
ios_test:
	stp	x29, x30, [sp, #-16]!
	sub	sp, sp, #4096
	sub	sp, sp, #1024
	add	x28, sp, #1024
	mov	x20, #-1
	mov	x22, #0
	/* Make a 256-entry CRC32 table without requiring CPU extensions. */
	mov	w9, #0
	mov	w10, #0x8320
	movk	w10, #0xedb8, lsl #16
crc_table:
	mov	w11, w9
	mov	w12, #8
crc_bit:
	ands	w13, w11, #1
	lsr	w11, w11, #1
	eor	w14, w11, w10
	csel	w11, w11, w14, eq
	subs	w12, w12, #1
	b.ne	crc_bit
	str	w11, [sp, x9, lsl #2]
	add	w9, w9, #1
	cmp	w9, #256
	b.ne	crc_table

	adr	x27, fail_launch_open
	adr	x0, launch_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	ios_report
	mov	x20, x0
	mov	x24, #(541600 & 65535)
	movk	x24, #(541600 >> 16), lsl #16
	mov	w26, #0x29ee
	movk	w26, #0x0dfa, lsl #16
	adr	x27, fail_launch_read
	b	ios_stream

ios_dyld:
	adr	x27, fail_dyld_open
	adr	x0, dyld_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	ios_report
	mov	x20, x0
	adr	x1, dyld_open
	mov	x2, #8
	bl	write_console
	mov	x24, #(922912 & 65535)
	movk	x24, #(922912 >> 16), lsl #16
	mov	w26, #0x5892
	movk	w26, #0x7ee7, lsl #16
	adr	x27, fail_map
	mov	x0, #0
	mov	x1, x24
	mov	x2, #1			/* PROT_READ */
	mov	x3, #2			/* MAP_PRIVATE */
	mov	x4, x20
	mov	x5, #0
	mov	x16, #SYS_mmap
	svc	#0x80
	b.cs	ios_close
	mov	x22, x0
	adr	x1, dyld_mapped
	mov	x2, #8
	bl	write_console
	adr	x27, fail_dyld_read

ios_stream:
	mov	x23, #0
	mov	w25, #-1
ios_read:
	mov	x0, x20
	mov	x1, x28
	mov	x2, #4096
	mov	x16, #SYS_read
	svc	#0x80
	b.cs	ios_finish
	sub	x9, x24, x23
	mov	x10, #4096
	cmp	x9, x10
	csel	x9, x9, x10, lo
	cmp	x0, x9
	b.ne	ios_finish
	cbz	x0, ios_eof
	mov	x10, #0
ios_bytes:
	ldrb	w11, [x28, x10]
	cbz	x22, ios_crc
	ldrb	w12, [x22, x23]
	cmp	w12, w11
	b.ne	ios_mismatch
ios_crc:
	eor	w11, w11, w25
	and	w11, w11, #255
	ldr	w12, [sp, x11, lsl #2]
	eor	w25, w12, w25, lsr #8
	add	x23, x23, #1
	add	x10, x10, #1
	cmp	x10, x0
	b.lo	ios_bytes
	b	ios_read
ios_eof:
	mvn	w25, w25
	cmp	w25, w26
	b.ne	ios_mismatch
	adr	x27, launch_ok
	cbz	x22, ios_close
ios_tail:
	ldrb	w11, [x22, x23]
	cbnz	w11, ios_mismatch
	add	x23, x23, #1
	tst	x23, #4095
	b.ne	ios_tail
	adr	x27, dyld_ok
	b	ios_finish
ios_mismatch:
	adr	x27, fail_data
ios_finish:
	cbz	x22, ios_close
	mov	x0, x22
	mov	x1, x24
	mov	x16, #SYS_munmap
	svc	#0x80
	b.cc	ios_close
	adr	x27, fail_unmap
ios_close:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	b.cc	ios_report
	adr	x27, fail_close
ios_report:
	mov	x1, x27
	mov	x2, #8
	bl	write_console
	adr	x9, launch_ok
	cmp	x27, x9
	b.eq	ios_dyld
	adr	x9, dyld_ok
	cmp	x27, x9
	b.eq	cache_begin
ios_return:
	add	sp, sp, #1024
	add	sp, sp, #4096
	ldp	x29, x30, [sp], #16
	ret

/* Reuse the 1 KiB CRC table. x28 points at one 4 KiB page. Below
 * the table reserve 4 KiB for the 42 descriptors, one copy of the
 * current header's mapping list, a path and a report. Never execute
 * cache contents. Read 4 KiB at a time in 16 KiB mapping windows. */
cache_begin:
	mov	x29, #0			/* nonzero during the dependency pass */
	sub	sp, sp, #4096
	mov	x22, #0			/* 0 main, 1..42 subcaches */
	mov	w25, #-1		/* rolling CRC over both ends of all ranges */
	mov	x26, #0			/* ranges verified */
	adr	x1, cache_start
	mov	x2, #8
	bl	write_console
cache_next:
	mov	x27, #1			/* open */
	add	x0, sp, #3072
	mov	x9, x0
	adr	x10, cache_path
cache_copy:
	ldrb	w11, [x10], #1
	strb	w11, [x9], #1
	cbnz	w11, cache_copy
	cbz	x22, cache_open
	/* The descriptor table was checked against the 20H392 CRC before
	 * using any of its names. Bound the suffix even on malformed input. */
	sub	x11, x22, #1
	mov	x10, #56
	mov	x12, sp
	madd	x12, x11, x10, x12
	ldp	x10, x11, [x12, #24]
	sub	x9, x9, #1
	stp	x10, x11, [x9]
	ldp	x10, x11, [x12, #40]
	stp	x10, x11, [x9, #16]
	strb	wzr, [x9, #32]
cache_open:
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	b.cs	cache_error
	mov	x20, x0
	cbnz	x29, cache_library
	mov	x27, #2			/* read header and check descriptors */
	mov	x1, x28
	mov	x2, #4096
	mov	x3, #0
	mov	x16, #SYS_pread		/* pread */
	svc	#0x80
	b.cs	cache_close
	cmp	x0, #4096
	b.ne	cache_close
	adr	x9, cache_magic
	ldp	x10, x11, [x9]
	ldp	x12, x13, [x28]
	cmp	x10, x12
	ccmp	x11, x13, #0, eq
	b.ne	cache_close
	ldp	w9, w24, [x28, #16]
	cmp	w9, #512
	b.ne	cache_close
	sub	w9, w24, #1
	cmp	w9, #3
	b.hi	cache_close
	add	x23, sp, #2560
	add	x9, x28, #512
	mov	x10, #0
cache_ranges:
	ldp	x11, x12, [x9], #16
	stp	x11, x12, [x23], #16
	add	x10, x10, #1
	cmp	x10, #8
	b.ne	cache_ranges
	sub	x23, x23, #128
	cbnz	x22, cache_uuid
	ldr	w9, [x28, #392]
	ldr	w10, [x28, #396]
	mov	w11, #0xa7f0
	movk	w11, #2, lsl #16
	cmp	w9, w11
	b.ne	cache_close
	cmp	w10, #42
	b.ne	cache_close
	mov	x0, x20
	mov	x1, sp
	mov	x2, #2352
	mov	x3, x11
	mov	x16, #SYS_pread
	svc	#0x80
	b.cs	cache_close
	cmp	x0, #2352
	b.ne	cache_close
	mov	x9, sp
	mov	x10, #2352
	bl	cache_crc
	mvn	w9, w25
	mov	w10, #0xd14b
	movk	w10, #0xf588, lsl #16
	cmp	w9, w10
	b.ne	cache_close
	mov	w25, #-1
	adr	x1, cache_table_ok
	mov	x2, #8
	bl	write_console
	b	cache_range
cache_uuid:
	sub	x9, x22, #1
	mov	x10, #56
	mov	x11, sp
	madd	x9, x9, x10, x11
	ldp	x10, x11, [x9]
	ldp	x12, x13, [x28, #88]
	cmp	x10, x12
	ccmp	x11, x13, #0, eq
	b.ne	cache_close
cache_range:
	ldp	x9, x10, [x23, #8]	/* size, position */
	cbz	x9, cache_close
	orr	x11, x9, x10
	tst	x11, #4095
	b.ne	cache_close
	lsr	x11, x11, #29
	cbnz	x11, cache_close
	add	x11, x9, x10
	mov	x12, #0x14000000
	cmp	x11, x12
	b.hi	cache_close
	sub	x11, x11, #4096
	add	x12, sp, #2720
	stp	x10, x11, [x12]
	mov	x12, #0
	str	x12, [sp, #2736]
cache_page:
	ldr	x12, [sp, #2736]
	add	x9, sp, #2720
	ldr	x3, [x9, x12, lsl #3]
	b	cache_sample
cache_library:
	ldr	w3, [x29, #4]
cache_sample:
	str	x3, [sp, #2744]
	mov	x27, #3			/* independent page read */
	mov	x0, x20
	mov	x1, x28
	mov	x2, #4096
	mov	x16, #SYS_pread
	svc	#0x80
	b.cs	cache_close
	cmp	x0, #4096
	b.ne	cache_close
	/* ARM64 user VM entries are 16 KiB even with a 4 KiB kernel.
	 * Unmap the exact returned base. Only the comparison uses a bias. */
	mov	x27, #4
	ldr	x5, [sp, #2744]
	bic	x5, x5, #0x3fff
	mov	x0, #0
	mov	x1, #16384
	mov	x2, #1
	mov	x3, #2
	mov	x4, x20
	mov	x16, #SYS_mmap
	svc	#0x80
	b.cs	cache_close
	ldr	x12, [sp, #2744]
	and	x12, x12, #0x3fff
	add	x12, x0, x12
	mov	x27, #5			/* mismatch */
	mov	x9, #0
cache_compare:
	ldr	x10, [x28, x9]
	ldr	x11, [x12, x9]
	cmp	x10, x11
	b.ne	cache_unmap
	add	x9, x9, #8
	cmp	x9, #4096
	b.ne	cache_compare
	mov	x27, #0
cache_unmap:
	mov	x1, #16384
	mov	x16, #SYS_munmap
	svc	#0x80
	b.cc	cache_unmapped
	mov	x27, #6
	cmp	x0, #22			/* EINVAL */
	b.ne	cache_close
	adr	x1, cache_invalid
	mov	x2, #8
	bl	write_console
cache_unmapped:
	cbnz	x27, cache_close
	mov	x9, x28
	mov	x10, #4096
	bl	cache_crc
	cbnz	x29, cache_library_advance
	ldr	x12, [sp, #2736]
	add	x12, x12, #1
	str	x12, [sp, #2736]
	cmp	x12, #2
	b.lo	cache_page
	add	x26, x26, #1
	add	x23, x23, #32
	mov	x27, #2
	subs	x24, x24, #1
	b.ne	cache_range
	mov	x27, #0
	b	cache_close
cache_library_advance:
	add	x26, x26, #1
	add	x29, x29, #8
	adr	x9, cache_libraries_end
	cmp	x29, x9
	b.hs	cache_close
	ldr	w9, [x29]
	cmp	w9, w22
	b.eq	cache_library
cache_close:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	b.cc	cache_closed
	mov	x27, #7
cache_closed:
	cbnz	x27, cache_error
	cbnz	x29, cache_library_next
	cbnz	x22, cache_increment
	adr	x1, cache_main_ok
	mov	x2, #8
	bl	write_console
cache_increment:
	add	x22, x22, #1
	cmp	x22, #29
	b.ne	cache_continue
	adr	x1, cache_first_ok
	mov	x2, #8
	bl	write_console
cache_continue:
	cmp	x22, #43
	b.lo	cache_next
	mov	x27, #8
	cmp	x26, #51
	b.ne	cache_error
	mvn	w9, w25
	mov	w10, #0x508c
	movk	w10, #0x0551, lsl #16
	cmp	w9, w10
	b.ne	cache_error
	adr	x1, cache_done
	mov	x2, #8
	bl	write_console
	adr	x29, cache_libraries
	mov	x26, #0
	mov	w25, #-1
cache_library_next:
	adr	x9, cache_libraries_end
	cmp	x29, x9
	b.hs	cache_library_result
	ldr	w22, [x29]
	b	cache_next
cache_library_result:
	mov	x22, #44
	mov	x27, #8
	cmp	x26, #38
	b.ne	cache_error
	mvn	w9, w25
	mov	w10, #0x3ee4
	movk	w10, #0x9338, lsl #16
	cmp	w9, w10
	b.ne	cache_error
	adr	x1, cache_libraries_ok
	b	cache_emit
cache_error:
	add	x1, sp, #3328
	adr	x9, cache_failure
	ldr	x10, [x9]
	str	x10, [x1]
	mov	w9, #10
	udiv	w10, w22, w9
	msub	w11, w10, w9, w22
	add	w10, w10, #'0'
	add	w11, w11, #'0'
	add	w12, w27, #'0'
	strb	w10, [x1, #4]
	strb	w11, [x1, #5]
	strb	w12, [x1, #6]
cache_emit:
	mov	x2, #8
	bl	write_console
	add	sp, sp, #4096
	b	ios_return

cache_crc:
	add	x13, sp, #4096
cache_crc_byte:
	ldrb	w11, [x9], #1
	eor	w11, w11, w25
	and	w11, w11, #255
	ldr	w12, [x13, x11, lsl #2]
	eor	w25, w12, w25, lsr #8
	subs	x10, x10, #1
	b.ne	cache_crc_byte
	ret

/* 20H392 member number and 4 KiB file offset, sorted by member.
 * check_jackpotlte_cache_reads.py derives these from launchd's dependency
 * graph. Two of the 36 headers and load-command lists span two pages. */
.p2align 2
cache_libraries:
	.long	1, 0x5c000
	.long	3, 0x6da8000
	.long	5, 0x5c000
	.long	5, 0xd6000
	.long	5, 0x6971000
	.long	5, 0x6af4000
	.long	5, 0x6b1a000
	.long	9, 0x1263000
	.long	9, 0x1264000
	.long	9, 0x1359000
	.long	11, 0x469c000
	.long	13, 0x16a6000
	.long	19, 0x3225000
	.long	19, 0x5f68000
	.long	19, 0x5f9e000
	.long	21, 0x1edb000
	.long	25, 0x86b000
	.long	25, 0x1179000
	.long	25, 0x1182000
	.long	25, 0x118f000
	.long	25, 0x11a9000
	.long	25, 0x11b3000
	.long	25, 0x11b8000
	.long	25, 0x11bc000
	.long	25, 0x11c5000
	.long	25, 0x11d0000
	.long	25, 0x1259000
	.long	25, 0x125d000
	.long	25, 0x126e000
	.long	25, 0x12a4000
	.long	25, 0x12a5000
	.long	25, 0x12e1000
	.long	25, 0x12e6000
	.long	25, 0x12f0000
	.long	33, 0x6674000
	.long	33, 0x66b7000
	.long	37, 0x4ca000
	.long	37, 0x381c000
cache_libraries_end:
cache_main_ok:	.ascii	"A8HX 09\n"
cache_libraries_ok: .ascii "A8HX 10\n"
cache_invalid:	.ascii	"A8HX 11\n"
cache_path:	.asciz	"/dev/a8hx/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
cache_magic:	.asciz	"dyld_v1   arm64"
cache_start:	.ascii	"A8HX 05\n"
cache_table_ok:	.ascii	"A8HX 06\n"
cache_first_ok:	.ascii	"A8HX 07\n"
cache_done:	.ascii	"A8HX 08\n"
cache_failure:	.ascii	"A8C 000\n"

launch_path:	.asciz	"/dev/a8hx/sbin/launchd"
dyld_path:	.asciz	"/dev/a8hx/usr/lib/dyld"
/* Eight-byte reports, decoded by the md0 console trace. */
launch_ok:	.ascii	"A8HX 01\n"
dyld_open:	.ascii	"A8HX 02\n"
dyld_mapped:	.ascii	"A8HX 03\n"
dyld_ok:	.ascii	"A8HX 04\n"
fail_launch_open:	.ascii	"A8HX E1\n"
fail_launch_read:	.ascii	"A8HX E2\n"
fail_dyld_open:	.ascii	"A8HX E3\n"
fail_map:	.ascii	"A8HX E4\n"
fail_dyld_read:	.ascii	"A8HX E5\n"
fail_data:	.ascii	"A8HX E6\n"
fail_unmap:	.ascii	"A8HX E7\n"
fail_close:	.ascii	"A8HX E8\n"
	.p2align 2
#endif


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
