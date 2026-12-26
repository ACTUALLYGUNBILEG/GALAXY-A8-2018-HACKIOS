#!/usr/bin/env python3
"""Apply the first SM-A530N hardware overrides to an A5XELTE XNU tree.

Run after the shared XNU patches and the A5XELTE/GICv2 patches:
    python tools/apply_jackpotlte_xnu.py work/xnu-8796.141.3

This prepares a single-core entry kernel. It does not build XNU or create a
Samsung BOOT image. The RAM window and timer route remain bring-up candidates.
"""
import argparse
from pathlib import Path


def apply_file(tree, rel, edits):
    path = tree / rel
    text = path.read_text()
    for old, new, expected in edits:
        if old in new and text.count(new) == expected:
            # Some insertions preserve the original anchor inside the new
            # text. Recognize those replacements before matching that anchor,
            # so rerunning source prep cannot duplicate the inserted code.
            continue
        found = text.count(old)
        if found == expected:
            text = text.replace(old, new)
        elif found == 0 and text.count(new) == expected:
            # The pinned donor patch stack already carries this exact override.
            # Accept it as-is so later device-specific edits remain repeatable.
            continue
        else:
            raise SystemExit(f"{rel}: expected {expected} occurrence(s), found {found}: {old!r}")
    return path, text


def normalize_a8_storage_hooks(tree):
    """Keep the A8 diagnostic storage hooks unique across patcher revisions."""
    conf_path = tree / "bsd/conf/files"
    conf_lines = conf_path.read_text().splitlines()
    conf_lines = [
        line for line in conf_lines
        if not line.startswith((
            "bsd/dev/jackpotlte_dwmmc.c",
            "bsd/dev/jackpotlte_emmc.c",
        ))
    ]
    anchor = "bsd/dev/sweet_ufs.c"
    if sum(line.startswith(anchor) for line in conf_lines) != 1:
        raise SystemExit(f"{conf_path}: expected the SWEET UFS anchor exactly once")
    anchor_index = next(i for i, line in enumerate(conf_lines) if line.startswith(anchor))
    conf_lines[anchor_index + 1:anchor_index + 1] = [
        "bsd/dev/jackpotlte_dwmmc.c\t\tstandard",
        "bsd/dev/jackpotlte_emmc.c\t\tstandard",
    ]
    conf_text = "\n".join(conf_lines) + "\n"
    if conf_path.read_text() != conf_text:
        conf_path.write_text(conf_text)
        print(f"normalized {conf_path.relative_to(tree)}")

    init_path = tree / "bsd/kern/bsd_init.c"
    init_text = init_path.read_text()
    declaration_lines = {
        "extern int jackpotlte_dwmmc_probe(void);",
        "extern void jackpotlte_emmc_probe(void);",
    }
    call_lines = {
        "(void)jackpotlte_dwmmc_probe();",
        "jackpotlte_emmc_probe();",
    }
    init_lines = [
        line for line in init_text.splitlines()
        if line.strip() not in (declaration_lines | call_lines)
    ]
    init_text = "\n".join(init_lines) + "\n"
    setconf_anchor = "static void\nsetconf(void)\n{"
    if init_text.count(setconf_anchor) != 1:
        raise SystemExit(f"{init_path}: expected setconf exactly once")
    init_text = init_text.replace(
        setconf_anchor,
        "extern int jackpotlte_dwmmc_probe(void);\n"
        "extern void jackpotlte_emmc_probe(void);\n\n"
        + setconf_anchor,
        1,
    )
    root_anchor = "\terr = IOFindBSDRoot(rootdevice, sizeof(rootdevice), &rootdev, &flags);\n"
    if init_text.count(root_anchor) != 1:
        raise SystemExit(f"{init_path}: expected IOFindBSDRoot call exactly once")
    init_text = init_text.replace(
        root_anchor,
        "\t(void)jackpotlte_dwmmc_probe();\n"
        "\tjackpotlte_emmc_probe();\n"
        + root_anchor,
        1,
    )
    if init_path.read_text() != init_text:
        init_path.write_text(init_text)
        print(f"normalized {init_path.relative_to(tree)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xnu_tree", type=Path)
    args = parser.parse_args()
    tree = args.xnu_tree.resolve()
    if not (tree / "osfmk/arm64/start.s").is_file():
        raise SystemExit(f"{tree}: not an XNU source tree")

    plans = {
        "bsd/vfs/vfs_conf.c": [
            ("extern  struct vfsops mockfs_vfsops;\n",
             "extern const struct vfsops a8_hx_vfsops;\n"
             "extern  struct vfsops mockfs_vfsops;\n", 1),
            ("#if MOCKFS\n\t/* If we are configured",
             "#if MOCKFS\n"
             "\t{\n"
             "\t\t.vfc_vfsops = &a8_hx_vfsops,\n"
             "\t\t.vfc_name = \"a8hx\",\n"
             "\t\t.vfc_typenum = 0x61386878,\n"
             "\t\t.vfc_flags = MNT_LOCAL,\n"
             "\t\t.vfc_vfsflags = VFC_VFSGENERICARGS | VFC_VFS64BITREADY,\n"
             "\t},\n"
             "\t/* If we are configured", 1),
            ("extern const struct vnodeopv_desc mockfs_vnodeop_opv_desc;\n",
             "extern const struct vnodeopv_desc mockfs_vnodeop_opv_desc;\n"
             "extern const struct vnodeopv_desc a8_hx_opv_desc;\n", 1),
            ("\t&mockfs_vnodeop_opv_desc,\n",
             "\t&mockfs_vnodeop_opv_desc,\n\t&a8_hx_opv_desc,\n", 1),
        ],
        # Match the embedded syscall table (including pid_hibernate) and
        # VM compressor interfaces for the iPhoneOS development target.
        # The control disk is a single MockFS executable. No HFS provider
        # is available on this board for the iPhoneOS kernel configuration.
        "config/MASTER.arm64.a5xelte": [
            ("medium msgb_large config_requires_u32_munging",
             "medium msgb_large config_embedded config_requires_u32_munging", 1),
            ("vm_pressure_events memorystatus", "vm_pressure_events jetsam memorystatus", 1),
            ("fifo mockfs sweet_hfs fs_compression", "fifo mockfs fs_compression", 1),
            # iPhoneOS DEVELOPMENT and DEBUG instrument integer arithmetic.
            # Select XNU's san/memory/ubsan_minimal.c just as MASTER.arm64.iPhoneOS does.
            ("VM_BASE dynamic_codesigning pgzalloc",
             "VM_BASE dynamic_codesigning ubsan_minimal pgzalloc", 2),
            ("options   CONFIG_VNODES=1024", "options   CONFIG_UBSAN_MINIMAL\t\t# <ubsan_minimal>\n"
             "options   CONFIG_VNODES=1024", 1),
        ],
        "pexpert/pexpert/arm64/A5XELTE.h": [(
            "#define A5XELTE_VTIMER_INTID         27\n",
            """#define A5XELTE_VTIMER_INTID         30

/* Galaxy A8 2018 SM-A530N / Exynos 7885 first-kernel values. */
#define A5_FB_PHYS                    0xEC000000
#define A5_FB_WIDTH                   1080
#define A5_FB_HEIGHT                  2220
#define A5_FB_STRIDE                  4320
#define A5_FB_2M_BLOCKS               10
#define A5_ENTRY_MARKER_PHYS          0xEC923FF8
#define A5_BOOT_MPIDR                 0x100
#define A5_USE_PHYS_TIMER             1
""", 1)],
        "iokit/bsddev/IOKitBSDInit.cpp": [
            ("extern boolean_t cpuid_vmm_present(void);\n",
             "extern boolean_t cpuid_vmm_present(void);\n"
             "#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
             "extern int jackpotlte_emmc_rootdev(dev_t *dev, int mode);\n"
             "#endif\n", 1),
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n//\n//\tSWEET: root on a GPT partition of the internal UFS",
             "#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
             "// A8: opt-in root on the selected read-only eMMC GPT partition.\n"
             "\tif (!strcmp(rdBootVar, \"emmcroot0\") || !strcmp(rdBootVar, \"a8hfsx\") || !strcmp(rdBootVar, \"a8file\")) {\n"
             "\t\tOSSafeReleaseNULL(matching);\n"
             "\t\tint emmc_error = jackpotlte_emmc_rootdev(root, !strcmp(rdBootVar, \"a8file\") ? 2 : !strcmp(rdBootVar, \"a8hfsx\"));\n"
             "\t\tif (emmc_error) {\n"
             "\t\t\tpanic(\"IOFindBSDRoot: A8 eMMC root unavailable: %d\", emmc_error);\n"
             "\t\t}\n"
             "\t\tstrlcpy(rootName, \"emmcroot0\", rootNameSize);\n"
             "\t\tIOLog(\"BSD root: %s, major %d, minor %d\\n\", rootName, major(*root), minor(*root));\n"
             "\t\t*oflags = 0;\n"
             "\t\tgoto iofrootx;\n"
             "\t}\n"
             "#endif\n\n"
             "#if defined(ARM64_BOARD_CONFIG_SWEET)\n//\n//\tSWEET: root on a GPT partition of the internal UFS", 1),
        ],
        "iokit/KernelConfigTables.cpp": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("    \"     'IONameMatch'     = 'xiaomi,sweet';\"\n",
             "#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
             "    \"     'IONameMatch'     = 'samsung,a5xelte';\"\n"
             "#else\n"
             "    \"     'IONameMatch'     = 'xiaomi,sweet';\"\n"
             "#endif\n", 1),
            ("    \"     'IONameMatch'     = 'qcom,kryo470';\"\n",
             "#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
             "    \"     'IONameMatch'     = 'arm,cortex-a53';\"\n"
             "#else\n"
             "    \"     'IONameMatch'     = 'qcom,kryo470';\"\n"
             "#endif\n", 1),
        ],
        "iokit/Kernel/IOPlatformExpert.cpp": [
            ("#include <libkern/crypto/sha1.h>\n",
             "#include <libkern/crypto/sha1.h>\n#include <libkern/crypto/crypto_internal.h>\n", 1),
            ("if (data2 && data2->getLength() == 4) {",
             "if (data2 && data2->getLength() == 4 && g_crypto_funcs &&\n"
             "\t\t\t    g_crypto_funcs->ccsha1_di && g_crypto_funcs->ccdigest_init_fn &&\n"
             "\t\t\t    g_crypto_funcs->ccdigest_update_fn) {", 1),
        ],
        # The diagnostic kernel has no corecrypto kext. Route the legacy AES
        # CBC/ECB API and the available SHA-256/MD5 paths through the portable
        # BearSSL implementations already staged by the build workflow.
        "libkern/crypto/corecrypto_aes.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("/* SWEET has a built-in portable AES provider for the legacy CBC/ECB API. */\n",
             "/* SWEET/A5XELTE diagnostics use portable AES for the legacy CBC/ECB API. */\n", 1),
        ],
        "libkern/crypto/sweet_aes.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_aes_ct.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_aes_ct_enc.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_aes_ct_dec.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_aes_ct_cbcenc.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_aes_ct_cbcdec.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/corecrypto_sha2.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            (" * SWEET has no corecrypto kext, so g_crypto_funcs stays NULL. SHA-256 uses\n",
             " * SWEET/A5XELTE diagnostics have no corecrypto kext. SHA-256 uses\n", 1),
        ],
        "libkern/crypto/corecrypto_md5.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("#else /* !ARM64_BOARD_CONFIG_SWEET */\n",
             "#else /* neither SWEET nor A5XELTE */\n", 1),
        ],
        "libkern/crypto/sweet_md5.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_enc32le.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "libkern/crypto/sweet_dec32le.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        "bsd/pthread/sweet_pthread_init.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ('    kprintf("SWEET pthread: libpthread-514.100.2 registered\\n");\n',
             '#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n'
             '    kprintf("A5XELTE pthread: libpthread-514.100.2 registered\\n");\n'
             '#else\n'
             '    kprintf("SWEET pthread: libpthread-514.100.2 registered\\n");\n'
             '#endif\n', 1),
            ("#endif /* ARM64_BOARD_CONFIG_SWEET */\n",
             "#endif /* SWEET || A5XELTE */\n", 1),
        ],
        "bsd/pthread/sweet_pthread_support.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("#endif /* ARM64_BOARD_CONFIG_SWEET */\n",
             "#endif /* SWEET || A5XELTE */\n", 1),
        ],
        "bsd/pthread/sweet_pthread_synch.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("#endif /* ARM64_BOARD_CONFIG_SWEET */\n",
             "#endif /* SWEET || A5XELTE */\n", 1),
        ],
        "bsd/sys/pthread_internal.h": [
            ("\t#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "\t#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
        ],
        # This diagnostic kernel has no AMFI kext. Register the donor's
        # deny-by-default interface so code-signature loading can safely
        # handle binaries without an entitlement provider.
        "bsd/kern/sweet_amfi.c": [
            ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n",
             "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n", 1),
            ("#endif /* ARM64_BOARD_CONFIG_SWEET */\n",
             "#endif /* SWEET || A5XELTE */\n", 1),
            ('\tprintf("SWEET AMFI: built-in interface registered (no entitlements)\\n");\n',
             '#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n'
             '\tprintf("A5XELTE AMFI: built-in interface registered (no entitlements)\\n");\n'
             '#else\n'
             '\tprintf("SWEET AMFI: built-in interface registered (no entitlements)\\n");\n'
             '#endif\n', 1),
        ],
        "bsd/conf/Makefile.template": [
            ("# This provider is built into SWEET; other boards use their normal kext.\n",
             "# This provider is built into SWEET and A5XELTE diagnostic kernels.\n", 1),
            ("ifeq ($(CURRENT_MACHINE_CONFIG),SWEET)\n",
             "ifneq ($(filter $(CURRENT_MACHINE_CONFIG),SWEET A5XELTE),)\n", 1),
        ],
        "osfmk/arm64/start.s": [
            ("MOV64\tx10, 0x469ff100", "MOV64\tx10, A5_ENTRY_MARKER_PHYS", 1),
            ("MOV64\tx10, 0x6705d0c0", "MOV64\tx10, (A5_FB_PHYS + 88 * A5_FB_STRIDE + 240 * 4)", 1),
            ("MOV64\tx10, 0x6707ecc0", "MOV64\tx10, (A5_FB_PHYS + 120 * A5_FB_STRIDE + 240 * 4)", 1),
            ("MOV64\tx10, 0x670a08c0", "MOV64\tx10, (A5_FB_PHYS + 152 * A5_FB_STRIDE + 240 * 4)", 1),
            ("MOV64\tx10, 0x670c24c0", "MOV64\tx10, (A5_FB_PHYS + 184 * A5_FB_STRIDE + 240 * 4)", 1),
            ("MOV64\tx10, 0x670e40c0", "MOV64\tx10, (A5_FB_PHYS + 216 * A5_FB_STRIDE + 240 * 4)", 1),
            ("mov\t\tx15, #4320", "mov\t\tx15, #A5_FB_STRIDE", 2),
            ("mov\tx15, #4320", "mov\tx15, #A5_FB_STRIDE", 3),
            ("MOV64\tx0, 0x67000000\n\tmov\t\tx4, x0\n\tmov\t\tx5, #5\n",
             "MOV64\tx0, A5_FB_PHYS\n\tmov\t\tx4, x0\n\tmov\t\tx5, #A5_FB_2M_BLOCKS\n", 1),
            ("MOV64\tx10, 0x67000000", "MOV64\tx10, A5_FB_PHYS", 1),
            ("mov\t\tx13, #5\nLa5_fb_attr:", "mov\t\tx13, #A5_FB_2M_BLOCKS\nLa5_fb_attr:", 1),
            ("/* Five 2 MiB blocks map the 1080x1920 scanout buffer VA=PA.",
             "/* A5_FB_2M_BLOCKS 2 MiB blocks map the scanout buffer VA=PA.", 1),
            ("MOV64\tx4, 0x67000000\n\tmov\tx5, #4320",
             "MOV64\tx4, A5_FB_PHYS\n\tmov\tx5, #A5_FB_STRIDE", 1),
        ],
        "iokit/Kernel/arm/SweetCPU.cpp": [
            ("\tuint32_t initialized = 0; /* release/acquire publication after initCPU sends SGI */",
             "\tuint32_t initialized = 0; /* release/acquire publication after local initCPU signal handling */", 1),
            ("extern \"C\" boolean_t sweet_cpu_signal_is_enabled(unsigned int cpu);\n",
             "extern \"C\" boolean_t sweet_cpu_signal_is_enabled(unsigned int cpu);\n"
             "extern \"C\" void cpu_signal_handler(void);\n", 1),
            ("\t/* The supplied ADT has cpu0 as the boot CPU and ascending A55 nodes. */\n"
             "\tif (topology->boot_cpu->cpu_id != 0 || topology->boot_cpu->phys_id != 0) {\n"
             "\t\tpanic(\"SWEET CPU: expected boot MPIDR 0 and logical CPU 0\");\n",
             "\t/* The ADT's single active CPU is the A53 boot core at MPIDR 0x100. */\n"
             "\tif (topology->boot_cpu->cpu_id != 0 || topology->boot_cpu->phys_id != A5_BOOT_MPIDR) {\n"
             "\t\tpanic(\"jackpotlte: expected boot MPIDR %#x and logical CPU 0\", A5_BOOT_MPIDR);\n", 1),
            ("\t/* Secondary startup runs at splsched: queue the self-IPI and return.\n"
             "\t * startAll waits for its delivery after the startup thread unmasks IRQs.\n"
             "\t * Waiting here with DAIF.I set would deadlock every secondary. */\n"
             "\tsignalCPU(this);",
             "\t/* This diagnostic ADT exposes only the already-running boot CPU. Clear\n"
             "\t * XNU's initial SIGPdisabled state locally; the donor GICv2 SGI path\n"
             "\t * can deadlock startup before ml_init_interrupt() completes. */\n"
             "\tcpu_signal_handler();", 1),
        ],
        "pexpert/arm/pe_fiq.c": [
            ("\t/* INTID 27 is the virtual timer PPI; SGI 1 is the local self signal. */\n"
             "\ta5_gic_write32(a5_gicd_base, 0x080,\n"
             "\t    a5_gic_read32(a5_gicd_base, 0x080) | (1U << 27) | (1U << 1));",
             "\t/* INTID 30 is the physical timer PPI; SGI 1 is the local self signal. */\n"
             "\ta5_gic_write32(a5_gicd_base, 0x080,\n"
             "\t    a5_gic_read32(a5_gicd_base, 0x080) | (1U << A5XELTE_VTIMER_INTID) | (1U << 1));", 1),
            ("\ta5_gic_write32(a5_gicd_base, 0x100, (1U << 27) | (1U << 1));",
             "\ta5_gic_write32(a5_gicd_base, 0x100, (1U << A5XELTE_VTIMER_INTID) | (1U << 1));", 1),
        ],
        "osfmk/arm64/machine_routines.c": [
            ('\t\t__builtin_arm_wsr64("CNTV_TVAL_EL0", (uint64_t)dec_value);\n',
             '#if defined(A5_USE_PHYS_TIMER)\n\t\t__builtin_arm_wsr64("CNTP_TVAL_EL0", (uint64_t)dec_value);\n#else\n\t\t__builtin_arm_wsr64("CNTV_TVAL_EL0", (uint64_t)dec_value);\n#endif\n', 1),
            ('\t\twide_val = __builtin_arm_rsr64("CNTV_TVAL_EL0");\n',
             '#if defined(A5_USE_PHYS_TIMER)\n\t\twide_val = __builtin_arm_rsr64("CNTP_TVAL_EL0");\n#else\n\t\twide_val = __builtin_arm_rsr64("CNTV_TVAL_EL0");\n#endif\n', 1),
            ('\tuint64_t cntv_ctl = __builtin_arm_rsr64("CNTV_CTL_EL0");\n',
             '#if defined(A5_USE_PHYS_TIMER)\n\tuint64_t cntv_ctl = __builtin_arm_rsr64("CNTP_CTL_EL0");\n#else\n\tuint64_t cntv_ctl = __builtin_arm_rsr64("CNTV_CTL_EL0");\n#endif\n', 1),
            ('\t__builtin_arm_wsr64("CNTV_CTL_EL0", cntvctl);\n'
             '\t/* disable the physical timer as a precaution, as its registers reset to architecturally unknown values */\n'
             '\t__builtin_arm_wsr64("CNTP_CTL_EL0", CNTP_CTL_EL0_IMASKED);\n',
             '#if defined(A5_USE_PHYS_TIMER)\n'
             '\t__builtin_arm_wsr64("CNTP_CTL_EL0", cntvctl);\n'
             '\t__builtin_arm_wsr64("CNTV_CTL_EL0", CNTV_CTL_EL0_IMASKED);\n'
             '#else\n'
             '\t__builtin_arm_wsr64("CNTV_CTL_EL0", cntvctl);\n'
             '\t/* disable the physical timer as a precaution, as its registers reset to architecturally unknown values */\n'
             '\t__builtin_arm_wsr64("CNTP_CTL_EL0", CNTP_CTL_EL0_IMASKED);\n'
             '#endif\n', 1),
        ],
    }

    pending = []
    for rel, edits in plans.items():
        pending.append(apply_file(tree, rel, edits))
    for path, text in pending:
        path.write_text(text)
        print(f"updated {path.relative_to(tree)}")

    normalize_a8_storage_hooks(tree)

    probe_path = tree / "bsd/dev/jackpotlte_dwmmc.c"
    probe_source = """/*
 * Read-only DesignWare MMC host-register preflight for Galaxy A8 2018.
 *
 * This diagnostic only maps the controller and reads registers. It does not
 * reset the host, send card commands, or write to eMMC. Keep it opt-in because
 * the controller's clock and power-domain state has not yet been confirmed
 * under XNU on SM-A530N.
 */
#include <sys/param.h>
#include <sys/errno.h>
#include <sys/systm.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include <machine/machine_routines.h>

extern vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);

#if defined(ARM64_BOARD_CONFIG_A5XELTE)

#define DW_MMC_BASE   0x13500000u
#define DW_MMC_SIZE   0x00002000u
#define DW_MMC_VERID   0x06c
#define DW_MMC_HCON    0x070
#define DW_MMC_CTRL    0x000
#define DW_MMC_PWREN   0x004
#define DW_MMC_CLKENA  0x010
#define DW_MMC_CTYPE   0x018
#define DW_MMC_STATUS  0x048

int
jackpotlte_dwmmc_probe(void)
{
\tuint32_t requested = 0;
\tDTEntry node;
\tuintptr_t const *reg = NULL;
\tunsigned int reg_size = 0;
\tvm_offset_t regs;
\tvolatile uint32_t *mmio;
\tuint32_t verid, hcon, ctrl, pwren, clkena, ctype, status;

\tif (!PE_parse_boot_argn("emmcprobe", &requested, sizeof(requested)) ||
\t    (requested != 1 && requested != 2)) {
\t\treturn 0;
\t}

\tprintf("A8 eMMC: read-only DW-MMC probe requested\\n");
\tif (SecureDTLookupEntry(NULL, "/jackpotlte-emmc", &node) != kSuccess ||
\t    SecureDTGetProperty(node, "reg", (void const **)&reg, &reg_size) != kSuccess ||
\t    reg_size < 2 * sizeof(uintptr_t) || reg[0] != DW_MMC_BASE ||
\t    reg[1] < DW_MMC_HCON + 4 || reg[1] > DW_MMC_SIZE) {
\t\tprintf("A8 eMMC: ADT controller range missing or too small\\n");
\t\treturn ENXIO;
\t}

\tregs = ml_io_map((vm_offset_t)reg[0], (vm_size_t)reg[1]);
\tif (regs == 0) {
\t\tprintf("A8 eMMC: controller register map failed\\n");
\t\treturn ENXIO;
\t}

\tmmio = (volatile uint32_t *)regs;
\tverid = mmio[DW_MMC_VERID / sizeof(uint32_t)];
\thcon = mmio[DW_MMC_HCON / sizeof(uint32_t)];
\tctrl = mmio[DW_MMC_CTRL / sizeof(uint32_t)];
\tpwren = mmio[DW_MMC_PWREN / sizeof(uint32_t)];
\tclkena = mmio[DW_MMC_CLKENA / sizeof(uint32_t)];
\tctype = mmio[DW_MMC_CTYPE / sizeof(uint32_t)];
\tstatus = mmio[DW_MMC_STATUS / sizeof(uint32_t)];

\tprintf("A8 eMMC: base=%#lx verid=%#x hcon=%#x ctrl=%#x "
\t    "pwren=%#x clkena=%#x ctype=%#x status=%#x\\n",
\t    (unsigned long)reg[0], verid, hcon, ctrl, pwren, clkena, ctype, status);
\tif (verid == 0 || verid == ~0U) {
\t\tprintf("A8 eMMC: no valid DW-MMC version read; host clock/power is unresolved\\n");
\t} else {
\t\tprintf("A8 eMMC: DW-MMC register window is readable; no card I/O was issued\\n");
\t}
\treturn 0;
}

#else
int
jackpotlte_dwmmc_probe(void)
{
\treturn 0;
}
#endif
"""
    if probe_path.exists():
        existing_probe = probe_path.read_text()
        legacy_probe = probe_source.replace(
            "(requested != 1 && requested != 2)", "requested != 1", 1
        )
        if existing_probe == legacy_probe:
            probe_path.write_text(probe_source)
            print(f"updated legacy {probe_path.relative_to(tree)}")
        elif existing_probe != probe_source:
            raise SystemExit(f"{probe_path}: refusing to replace different source")
    else:
        probe_path.write_text(probe_source)
        print(f"created {probe_path.relative_to(tree)}")

    emmc_path = tree / "bsd/dev/jackpotlte_emmc.c"
    emmc_source_path = Path(__file__).resolve().with_name("jackpotlte_emmc.c")
    if not emmc_source_path.is_file():
        raise SystemExit(f"missing A8 eMMC source: {emmc_source_path}")
    emmc_source = emmc_source_path.read_text()
    for header in ("jackpotlte_ext4.h", "jackpotlte_hfsx.h", "jackpotlte_vnode.h"):
        emmc_source = emmc_source.replace(f'#include "{header}"', emmc_source_path.with_name(header).read_text())
    if emmc_path.exists():
        if emmc_path.read_text() != emmc_source:
            raise SystemExit(f"{emmc_path}: refusing to replace different source")
    else:
        emmc_path.write_text(emmc_source)
        print(f"created {emmc_path.relative_to(tree)}")
    print("jackpotlte XNU source overrides applied; kernel not built")


if __name__ == "__main__":
    main()
