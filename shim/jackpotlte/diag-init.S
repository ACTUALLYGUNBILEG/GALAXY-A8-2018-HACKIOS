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
	bl	cache_name
	b	cache_open
cache_name:
	add	x0, sp, #3072
	mov	x9, x0
	adr	x10, cache_path
cache_copy:
	ldrb	w11, [x10], #1
	strb	w11, [x9], #1
	cbnz	w11, cache_copy
	cbz	x22, cache_named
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
cache_named:
	ret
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
	mov	x2, #8
	bl	write_console

/* Keep all cache ranges live, read-only and non-executable. The input
 * file never controls a MAP_FIXED destination. Use only the static
 * 20H392 table checked by the host against every descriptor. Reserve
 * an unrelated private span anywhere, retaining PROT_NONE in gaps.
 * x23 row, x24 reservation, x26 end, x27 failure, x29 query status. */
	adr	x1, vm377
	bl	vm_report
	bl	region_query
	mov	x29, x0
	str	x1, [sp, #2792]
	adr	x1, vm361
	add	x1, x1, x29, lsl #3
	bl	vm_report
	cmp	x29, #3
	b.eq	private_return
	mov	x0, #0
	bl	private_size
	mov	x2, #0
	mov	x3, #0x1002		/* MAP_PRIVATE | MAP_ANON */
	mov	x4, #-1
	mov	x5, #0
	mov	x16, #SYS_mmap
	svc	#0x80
	b.cs	private_reserve_fail
	mov	x24, x0
	bl	private_size
	adds	x26, x24, x1
	b.cs	private_bad
	tst	x24, #16383
	b.ne	private_bad
	adr	x1, vm365
	bl	vm_report
	adr	x23, private_table
	mov	x28, x24		/* exclusive end of last mapping */
	mov	x22, #0
private_open:
	bl	cache_name
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	mov	x27, #1
	b.cs	private_member_error
	mov	x20, x0
private_map:
	ldp	w9, w10, [x23]
	ldp	w1, w5, [x23, #8]
	mov	x27, #2
	cmp	w9, w22
	b.ne	private_close
	cbz	x1, private_close
	orr	x9, x10, x1
	orr	x9, x9, x5
	tst	x9, #16383
	b.ne	private_close
	adds	x0, x24, x10
	b.cs	private_close
	cmp	x0, x28
	b.lo	private_close
	adds	x28, x0, x1
	b.cs	private_close
	cmp	x28, x26
	b.hi	private_close
	str	x0, [sp, #2784]
	mov	x2, #1			/* PROT_READ */
	mov	x3, #0x12		/* MAP_PRIVATE | MAP_FIXED inside reservation */
	mov	x4, x20
	mov	x16, #SYS_mmap
	svc	#0x80
	mov	x27, #4
	b.cs	private_close
	ldr	x9, [sp, #2784]
	cmp	x9, x0
	b.ne	private_close
	mov	x27, #0
	add	x23, x23, #16
	adr	x9, private_table_end
	cmp	x23, x9
	b.hs	private_close
	ldr	w10, [x23]
	cmp	w10, w22
	b.eq	private_map
private_close:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	b.cc	private_closed
	mov	x27, #7
private_closed:
	cbnz	x27, private_member_error
	add	x22, x22, #1
	cmp	x22, #43
	b.lo	private_open
	adr	x9, private_table_end
	cmp	x23, x9
	b.ne	private_bad
	cmp	x28, x26
	b.ne	private_bad
	adr	x1, vm366
	bl	vm_report
	mov	w25, #-1
	adr	x23, private_table
private_ranges:
	ldr	w9, [x23, #4]
	add	x9, x24, x9
	mov	x10, #4096
	bl	cache_crc
	ldp	w9, w10, [x23, #4]
	add	x9, x24, x9
	add	x9, x9, x10
	sub	x9, x9, #4096
	mov	x10, #4096
	bl	cache_crc
	add	x23, x23, #16
	adr	x9, private_table_end
	cmp	x23, x9
	b.lo	private_ranges
	mvn	w9, w25
	mov	w10, #0x508c
	movk	w10, #0x0551, lsl #16
	cmp	w9, w10
	b.ne	private_range_fail
	adr	x1, vm367
	bl	vm_report
	mov	w25, #-1
	adr	x23, private_edges
private_segments:
	ldr	w9, [x23], #4
	add	x9, x9, x24
	mov	x10, #16384
	bl	cache_crc
	adr	x9, private_edges_end
	cmp	x23, x9
	b.lo	private_segments
	mvn	w9, w25
	mov	w10, #0x6026
	movk	w10, #0xa801, lsl #16
	cmp	w9, w10
	b.ne	private_segment_fail
	adr	x1, vm368
	bl	vm_report
	mov	x27, #0
	b	private_release
private_member_error:
	bl	cache_error_message
	b	private_failed
private_range_fail:
	adr	x1, vm373
	b	private_failed
private_segment_fail:
	adr	x1, vm374
	b	private_failed
private_bad:
	adr	x1, vm372
private_failed:
	bl	vm_report
	mov	x27, #1
private_release:
	mov	x0, x24
	bl	private_size
	mov	x16, #SYS_munmap
	svc	#0x80
	b.cs	private_release_fail
	adr	x1, vm369
	bl	vm_report
	cbnz	x27, private_return
	bl	region_query
	cmp	x29, x0
	b.ne	private_changed
	ldr	x9, [sp, #2792]
	cmp	x9, x1
	b.ne	private_changed
	adr	x1, vm370
	bl	vm_report
	b	dyld_services
private_changed:
	adr	x1, vm376
	b	cache_emit
private_release_fail:
	adr	x1, vm375
	b	cache_emit
private_reserve_fail:
	adr	x1, vm371
	b	cache_emit
/* Compare the prerequisites observed in the 20H392 PC trace with
 * actual services available to the static diagnostic. Never call a
 * policy with synthetic arguments. Keep the two results independent. */
dyld_services:
	adr	x1, ds378
	bl	vm_report
	adr	x1, ds382
	bl	vm_report
	mov	x9, #0x4000
	movk	x9, #0xffff, lsl #16
	movk	x9, #0xf, lsl #32	/* _COMM_PAGE64_RO_ADDRESS */
	ldrb	w10, [x9, #0x37]
	ldrb	w11, [x9, #0x25]
	adr	x1, ds385
	cmp	w11, #14
	b.ne	ds_pages
	cmp	w10, #12
	adr	x12, ds383
	csel	x1, x12, x1, eq
	cmp	w10, #14
	adr	x12, ds384
	csel	x1, x12, x1, eq
ds_pages:
	adr	x9, ds385
	cmp	x1, x9
	cset	w27, eq
	bl	vm_report

	/* Prove the mounted bundle path works for PID 1, including the
	 * last partial page and EOF. Leave the noexec mount unchanged. */
	adr	x0, spring_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	adr	x1, ds456
	b.cs	ds_sb_result
	mov	x20, x0
	mov	x24, #(112960 & 65535)
	movk	x24, #(112960 >> 16), lsl #16
	mov	w25, #-1
	adr	x26, ds457
ds_sb_next:
	mov	x0, x20
	add	x1, sp, #4096
	add	x1, x1, #1024
	mov	x2, #4096
	mov	x16, #SYS_read
	svc	#0x80
	b.cs	ds_sb_close
	mov	x10, #4096
	cmp	x24, x10
	csel	x10, x24, x10, lo
	cmp	x0, x10
	b.ne	ds_sb_close
	cbz	x0, ds_sb_eof
	sub	x24, x24, x10
	add	x9, sp, #4096
	add	x9, x9, #1024
	bl	cache_crc
	b	ds_sb_next
ds_sb_eof:
	mvn	w25, w25
	mov	w9, #0x144f
	movk	w9, #0x5935, lsl #16
	cmp	w25, w9
	adr	x9, ds455
	csel	x26, x9, x26, eq
ds_sb_close:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	adr	x9, ds458
	csel	x1, x9, x26, cs
ds_sb_result:
	adr	x9, ds455
	cmp	x1, x9
	csinc	w27, w27, wzr, eq
	bl	vm_report

	/* Change only an owned scratch mapping. */
	mov	x0, #0
	mov	x1, #0x4000
	mov	x2, #3
	mov	x3, #0x1002
	mov	x4, #-1
	mov	x5, #0
	mov	x16, #SYS_mmap
	svc	#0x80
	adr	x1, ds387
	b.cs	cache_emit
	mov	x24, x0
	mov	w9, #0x55a8
	str	w9, [x24]
	mov	x1, #0x4000
	mov	x2, #1
	mov	x16, #74		/* mprotect(PROT_READ) */
	svc	#0x80
	adr	x25, ds388
	b.cs	ds_unmap
	ldr	w9, [x24]
	mov	w10, #0x55a8
	cmp	w9, w10
	b.ne	ds_unmap
	adr	x25, ds386
ds_unmap:
	mov	x0, x24
	mov	x1, #0x4000
	mov	x16, #SYS_munmap
	svc	#0x80
	adr	x1, ds389
	b.cs	cache_emit
	adr	x9, ds386
	cmp	x9, x25
	mov	x1, x25
	b.ne	cache_emit
	bl	vm_report

	mov	x16, #-28		/* task_self_trap */
	svc	#0x80
	adr	x1, ds391
	cbz	w0, cache_emit
	mov	w22, w0
	mov	x16, #-26		/* mach_reply_port */
	svc	#0x80
	mov	w23, w0
	adr	x25, ds391
	cbz	w23, ds_first_error
	adr	x1, ds390
	bl	vm_report
	mov	x16, #372		/* thread_selfid */
	svc	#0x80
	adr	x25, ds393
	b.cs	ds_drop_ports
	cbz	x0, ds_drop_ports

	/* Save, set and restore this thread's own aligned TSD base. */
	bl	ds_get_tls
	mov	x24, x0
	add	x26, sp, #1024
	mov	x0, x26
	bl	ds_set_tls
	bl	ds_get_tls
	mov	x28, x0
	mov	x0, x24
	bl	ds_set_tls
	bl	ds_get_tls
	adr	x25, ds394
	cmp	x24, x0
	b.ne	ds_drop_ports
	cmp	x28, x26
	b.ne	ds_drop_ports
	adr	x1, ds392
	bl	vm_report

	/* Keep the initial task-self send right for process lifetime.
	 * Drop only a verified extra reference to the same live name. */
	mov	x16, #-28
	svc	#0x80
	adr	x25, ds460
	cmp	w0, w22
	b.ne	ds_drop_ports
	mov	w1, w22
	mov	x16, #-18
	svc	#0x80
	adr	x25, ds461
	adr	x9, ds469
	cmp	w0, #20			/* KERN_INVALID_CAPABILITY */
	csel	x25, x9, x25, eq
	cbnz	w0, ds_drop_ports
	adr	x1, ds459
	bl	vm_report

	/* task.defs task_info(3405), TASK_AUDIT_TOKEN. mach_msg2 uses
	 * packed header fields in x2..x4, then reads the inline body.
	 * Bound both waits and check the kernel's PID independently. */
	adr	x1, ds468
	bl	vm_report
	mov	x0, sp
	mov	x1, #0x113		/* send + receive, both timeouts */
	movk	x1, #2, lsl #32		/* MACH64_SEND_KOBJECT_CALL */
	mov	x2, #0x1513		/* COPY_SEND, MAKE_SEND_ONCE */
	movk	x2, #40, lsl #32
	orr	x3, x22, x23, lsl #32
	mov	x4, #3405
	lsl	x4, x4, #32
	lsl	x5, x23, #32
	mov	x6, #256
	mov	x7, #1000
	stp	x2, x3, [sp]
	mov	x9, #0x100000000	/* NDR, little-endian */
	stp	x4, x9, [sp, #16]
	mov	x9, #15
	movk	x9, #8, lsl #32
	str	x9, [sp, #32]
	mov	x16, #-47
	svc	#0x80
	adr	x25, ds463
	cbnz	w0, ds_drop_ports
	adr	x25, ds464
	ldr	w9, [sp]
	tbnz	w9, #31, ds_drop_ports
	ldr	w9, [sp, #20]
	cmp	w9, #3505
	b.ne	ds_drop_ports
	ldr	w9, [sp, #4]
	cmp	w9, #72
	b.ne	ds_drop_ports
	ldr	w9, [sp, #32]
	cbnz	w9, ds_drop_ports
	ldr	w9, [sp, #36]
	cmp	w9, #8
	b.ne	ds_drop_ports
	adr	x25, ds465
	ldr	w9, [sp, #60]		/* audit_token.val[5] */
	cmp	w9, #1
	b.ne	ds_drop_ports
	adr	x1, ds462
	bl	vm_report
	str	xzr, [sp, #2048]
	mov	w0, w22
	add	x1, sp, #2048
	mov	x2, #0x4000
	movk	x2, #4, lsl #16
	mov	x3, #1
	movk	x3, #0x3c00, lsl #16
	mov	x16, #-10		/* mach_vm_allocate */
	svc	#0x80
	adr	x25, ds396
	cbnz	w0, ds_drop_ports
	ldr	x24, [sp, #2048]
	adr	x1, ds395
	bl	vm_report
	mov	w0, w22
	add	x1, x24, #0x40000
	mov	x2, #0x4000
	mov	x3, #1
	mov	x4, #0
	mov	x16, #-14		/* maximum protection NONE on final 16 KiB */
	svc	#0x80
	adr	x25, ds398
	cbnz	w0, ds_free
	add	x9, x24, #0x40000
	str	x24, [x24]
	stur	x9, [x9, #-8]
	ldr	x10, [x24]
	ldur	x11, [x9, #-8]
	cmp	x10, x24
	b.ne	ds_free
	cmp	x11, x9
	b.ne	ds_free
	adr	x1, ds397
	bl	vm_report
	mov	x25, #0
ds_free:
	mov	w0, w22
	mov	x1, x24
	mov	x2, #0x4000
	movk	x2, #4, lsl #16
	mov	x16, #-12		/* mach_vm_deallocate */
	svc	#0x80
	adr	x1, ds399
	cbnz	w0, ds_vm_status
	adr	x1, ds466
ds_vm_status:
	adr	x9, ds466
	cmp	x1, x9
	csinc	w27, w27, wzr, eq
	bl	vm_report
ds_drop_ports:
	cbz	x25, ds_receive
	mov	x1, x25
	bl	vm_report
	mov	w27, #1
ds_receive:
	mov	w0, w22
	mov	w1, w23
	mov	w2, #1			/* MACH_PORT_RIGHT_RECEIVE */
	mov	w3, #-1
	mov	x16, #-19
	svc	#0x80
	adr	x25, ds446
	adr	x9, ds470
	cmp	w0, #17			/* KERN_INVALID_RIGHT */
	csel	x25, x9, x25, eq
	cbnz	w0, ds_first_error
	adr	x1, ds467
	bl	vm_report
	cbnz	w27, ds_getpath
	adr	x1, ds445
	bl	vm_report
	b	ds_getpath
ds_first_error:
	mov	x1, x25
	bl	vm_report
	mov	w27, #1
ds_getpath:
	mov	x16, #SYS_getpid
	svc	#0x80
	adr	x1, ds454
	b.cs	cache_emit
	cmp	x0, #1
	b.ne	cache_emit
	adr	x0, launch_path
	mov	x1, #O_RDONLY
	mov	x2, #0
	mov	x16, #SYS_open
	svc	#0x80
	adr	x1, ds448
	b.cs	cache_emit
	mov	x20, x0
	strb	wzr, [sp]
	mov	x1, #50			/* F_GETPATH */
	mov	x2, sp
	mov	x16, #92
	svc	#0x80
	b.cc	ds_compare
	cmp	x0, #2
	adr	x25, ds449
	adr	x9, ds450
	csel	x25, x25, x9, eq
	b	ds_close
ds_compare:
	adr	x25, ds451
	adr	x9, launch_path
	mov	x10, sp
ds_next:
	ldrb	w11, [x9], #1
	ldrb	w12, [x10], #1
	cmp	w11, w12
	b.ne	ds_close
	cbnz	w11, ds_next
	adr	x25, ds447
ds_close:
	mov	x0, x20
	mov	x16, #SYS_close
	svc	#0x80
	adr	x1, ds452
	b.cs	cache_emit
	adr	x9, ds447
	mov	x1, x25
	cmp	x9, x25
	b.ne	cache_emit
	bl	vm_report
	cbnz	w27, private_return
	adr	x1, ds453
	b	cache_emit
ds_get_tls:
	mov	x3, #3
	b	ds_platform
ds_set_tls:
	mov	x3, #2
ds_platform:
	mov	x16, #0x80000000
	svc	#0x80
	ret

private_return:
	add	sp, sp, #4096
	b	ios_return
private_size:
	mov	x1, #0x4000
	movk	x1, #0xaade, lsl #16
	ret
vm_report:
	mov	x2, #8
	b	write_console

/* SYS_shared_region_check_np requires a non-null output pointer.
 * Preserve ENOMEM, absent region, and an existing address separately. */
region_query:
	str	xzr, [sp, #2800]
	add	x0, sp, #2800
	mov	x16, #294
	svc	#0x80
	b.cc	region_address
	mov	x1, #0
	cmp	x0, #12
	b.eq	region_empty
	cmp	x0, #22
	mov	x0, #1
	mov	x9, #3
	csel	x0, x0, x9, eq
	ret
region_empty:
	mov	x0, #0
	ret
region_address:
	ldr	x1, [sp, #2800]
	cmp	x1, #0
	mov	x0, #2
	cinc	x0, x0, eq
	ret

cache_error:
	bl	cache_error_message
	b	cache_emit
cache_error_message:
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
	ret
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
/* Generated from the verified local 20H392 cache. Each row holds the
 * member, relative address, length and file offset. The last array
 * selects 16 KiB windows at the 173 launchd library segment boundaries. */
.p2align 3
private_table:
	.long	0, 0x0, 0x5c000, 0x0
	.long	1, 0x5c000, 0x6d1c000, 0x0
	.long	2, 0x6d78000, 0x14000, 0x0
	.long	3, 0x6d8c000, 0x6e30000, 0x0
	.long	4, 0xdbbc000, 0x28000, 0x0
	.long	5, 0xdbe4000, 0x6d04000, 0x0
	.long	6, 0x148e8000, 0x58000, 0x0
	.long	7, 0x14940000, 0x6dd8000, 0x0
	.long	8, 0x1b718000, 0x40000, 0x0
	.long	9, 0x1b758000, 0x6e2c000, 0x0
	.long	10, 0x22584000, 0x60000, 0x0
	.long	11, 0x225e4000, 0x6e3c000, 0x0
	.long	12, 0x29420000, 0x5c000, 0x0
	.long	13, 0x2947c000, 0x66c4000, 0x0
	.long	14, 0x2fb40000, 0x60000, 0x0
	.long	15, 0x2fba0000, 0x6d8c000, 0x0
	.long	16, 0x3692c000, 0x6c000, 0x0
	.long	17, 0x36998000, 0x5cb8000, 0x0
	.long	18, 0x3c650000, 0x58000, 0x0
	.long	19, 0x3c6a8000, 0x666c000, 0x0
	.long	20, 0x42d14000, 0x3c000, 0x0
	.long	21, 0x42d50000, 0x6d94000, 0x0
	.long	22, 0x49ae4000, 0x68000, 0x0
	.long	23, 0x49b4c000, 0x6d78000, 0x0
	.long	24, 0x508c4000, 0x78000, 0x0
	.long	25, 0x5093c000, 0x4f94000, 0x0
	.long	26, 0x558d0000, 0x38000, 0x0
	.long	27, 0x55908000, 0x5c000, 0x0
	.long	27, 0x55964000, 0x53b0000, 0x5c000
	.long	27, 0x5cd14000, 0x5df0000, 0x540c000
	.long	27, 0x64b04000, 0x18000, 0xb1fc000
	.long	28, 0x64b1c000, 0x5c000, 0x0
	.long	28, 0x64b78000, 0x1298000, 0x5c000
	.long	29, 0x65e10000, 0x6df8000, 0x0
	.long	30, 0x6cc08000, 0x78000, 0x0
	.long	31, 0x6cc80000, 0x62ac000, 0x0
	.long	32, 0x72f2c000, 0x88000, 0x0
	.long	33, 0x72fb4000, 0x6e34000, 0x0
	.long	34, 0x79de8000, 0x98000, 0x0
	.long	35, 0x79e80000, 0x6e30000, 0x0
	.long	36, 0x80cb0000, 0x74000, 0x0
	.long	37, 0x80d24000, 0x6d60000, 0x0
	.long	38, 0x87a84000, 0x88000, 0x0
	.long	39, 0x87b0c000, 0x52bc000, 0x0
	.long	40, 0x8cdc8000, 0x84000, 0x0
	.long	41, 0x8ce4c000, 0x5c000, 0x0
	.long	41, 0x8cea8000, 0x2994000, 0x5c000
	.long	41, 0x9183c000, 0x3798000, 0x29f0000
	.long	41, 0x96fd4000, 0x10000, 0x6188000
	.long	42, 0x96fe4000, 0x5c000, 0x0
	.long	42, 0x97040000, 0x13da4000, 0x5c000
private_table_end:
private_edges:
	.long	0xb8000, 0xf0000, 0x1db4000, 0x6d74000, 0xdb34000, 0xdbb4000
	.long	0xdc40000, 0xdcb8000, 0x14554000, 0x14574000, 0x146d8000, 0x146fc000
	.long	0x1477c000, 0x1c9b8000, 0x1c9d4000, 0x1cab0000, 0x1cac8000, 0x26c80000
	.long	0x26ca0000, 0x2ab20000, 0x2ab2c000, 0x3f8cc000, 0x3f8d4000, 0x42610000
	.long	0x42644000, 0x42648000, 0x44c28000, 0x44c58000, 0x511a4000, 0x511bc000
	.long	0x51ab4000, 0x51abc000, 0x51ac8000, 0x51ae4000, 0x51aec000, 0x51af0000
	.long	0x51af4000, 0x51af8000, 0x51b00000, 0x51b08000, 0x51b0c000, 0x51b94000
	.long	0x51b98000, 0x51ba8000, 0x51bdc000, 0x51be0000, 0x51c1c000, 0x51c20000
	.long	0x51c28000, 0x51c2c000, 0x55964000, 0x561c4000, 0x561c8000, 0x568f0000
	.long	0x568f4000, 0x57400000, 0x57404000, 0x57424000, 0x580dc000, 0x582c0000
	.long	0x595b8000, 0x599c4000, 0x599c8000, 0x59bec000, 0x5ab10000, 0x5ab14000
	.long	0x5ab54000, 0x5ab58000, 0x5ab5c000, 0x5ab60000, 0x5ab64000, 0x5cd14000
	.long	0x5cff8000, 0x5cffc000, 0x5d284000, 0x5d28c000, 0x5d294000, 0x5d298000
	.long	0x5d2a0000, 0x5d444000, 0x5d8a8000, 0x5da78000, 0x5e438000, 0x5e4f8000
	.long	0x5e630000, 0x5ee70000, 0x5ee78000, 0x5ee7c000, 0x5f3e4000, 0x5f3fc000
	.long	0x61ac0000, 0x61ac8000, 0x61d30000, 0x61d34000, 0x61d38000, 0x61d3c000
	.long	0x61d74000, 0x61d84000, 0x61dc0000, 0x61dd4000, 0x61df0000, 0x61e0c000
	.long	0x6203c000, 0x624d0000, 0x629fc000, 0x62a00000, 0x79628000, 0x79668000
	.long	0x79670000, 0x811ec000, 0x811f0000, 0x84540000, 0x84544000, 0x8e648000
	.long	0x8e654000, 0x8ed94000, 0x8f0bc000, 0x97040000, 0xaade0000
private_edges_end:
vm361:	.ascii	"A8V 361\n"
vm362:	.ascii	"A8V 362\n"
vm363:	.ascii	"A8V 363\n"
vm364:	.ascii	"A8V 364\n"
vm365:	.ascii	"A8V 365\n"
vm366:	.ascii	"A8V 366\n"
vm367:	.ascii	"A8V 367\n"
vm368:	.ascii	"A8V 368\n"
vm369:	.ascii	"A8V 369\n"
vm370:	.ascii	"A8V 370\n"
vm371:	.ascii	"A8V 371\n"
vm372:	.ascii	"A8V 372\n"
vm373:	.ascii	"A8V 373\n"
vm374:	.ascii	"A8V 374\n"
vm375:	.ascii	"A8V 375\n"
vm376:	.ascii	"A8V 376\n"
vm377:	.ascii	"A8V 377\n"
ds378:	.ascii	"A8D 378\n"
ds382:	.ascii	"A8D 382\n"
ds383:	.ascii	"A8D 383\n"
ds384:	.ascii	"A8D 384\n"
ds385:	.ascii	"A8D 385\n"
ds386:	.ascii	"A8D 386\n"
ds387:	.ascii	"A8D 387\n"
ds388:	.ascii	"A8D 388\n"
ds389:	.ascii	"A8D 389\n"
ds390:	.ascii	"A8D 390\n"
ds391:	.ascii	"A8D 391\n"
ds392:	.ascii	"A8D 392\n"
ds393:	.ascii	"A8D 393\n"
ds394:	.ascii	"A8D 394\n"
ds395:	.ascii	"A8D 395\n"
ds396:	.ascii	"A8D 396\n"
ds397:	.ascii	"A8D 397\n"
ds398:	.ascii	"A8D 398\n"
ds399:	.ascii	"A8D 399\n"
ds445:	.ascii	"A8D 445\n"
ds446:	.ascii	"A8D 446\n"
ds447:	.ascii	"A8D 447\n"
ds448:	.ascii	"A8D 448\n"
ds449:	.ascii	"A8D 449\n"
ds450:	.ascii	"A8D 450\n"
ds451:	.ascii	"A8D 451\n"
ds452:	.ascii	"A8D 452\n"
ds453:	.ascii	"A8D 453\n"
ds454:	.ascii	"A8D 454\n"
ds455:	.ascii	"A8D 455\n"
ds456:	.ascii	"A8D 456\n"
ds457:	.ascii	"A8D 457\n"
ds458:	.ascii	"A8D 458\n"
ds459:	.ascii	"A8D 459\n"
ds460:	.ascii	"A8D 460\n"
ds461:	.ascii	"A8D 461\n"
ds462:	.ascii	"A8D 462\n"
ds463:	.ascii	"A8D 463\n"
ds464:	.ascii	"A8D 464\n"
ds465:	.ascii	"A8D 465\n"
ds466:	.ascii	"A8D 466\n"
ds467:	.ascii	"A8D 467\n"
ds468:	.ascii	"A8D 468\n"
ds469:	.ascii	"A8D 469\n"
ds470:	.ascii	"A8D 470\n"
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

spring_path:	.asciz	"/dev/a8hx/System/Library/CoreServices/SpringBoard.app/SpringBoard"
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
