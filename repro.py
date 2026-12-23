#!/usr/bin/env python3
# Reproducer for unicorn-engine/unicorn#2534
#
# On an aarch64 host, a valid AArch32 NEON vqadd.s64 crashes the whole process
# with SIGILL (exit 132) the first time the block runs. Unicorn's TCG aarch64
# backend emits the reserved .1d vector form instead of the scalar instruction.
#
#   pip install unicorn==2.1.4   # (on an aarch64 host: Apple Silicon / Arm server)
#   python3 repro.py

import struct
from unicorn import *
from unicorn import arm_const as A

u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
u.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_A15)
u.mem_map(0x10000, 0x1000)
u.reg_write(A.UC_ARM_REG_C1_C0_2, 0xF << 20)   # CPACR: enable CP10/CP11
u.reg_write(A.UC_ARM_REG_FPEXC, 1 << 30)        # FPEXC.EN
u.reg_write(A.UC_ARM_REG_D1, 1)
u.reg_write(A.UC_ARM_REG_D2, 1)

u.mem_write(0x10000, struct.pack('<I', 0xf2310012))  # vqadd.s64 d0, d1, d2
u.emu_start(0x10000, 0x10004)                        # <-- SIGILL on an Arm host

print("d0 =", hex(u.reg_read(A.UC_ARM_REG_D0)))      # never reached before the fix
