# A legal guest instruction crashes Unicorn on every Arm host

Short version: on any aarch64 host — Apple Silicon, Arm servers — a handful of perfectly legal AArch32 NEON instructions make [Unicorn](https://github.com/unicorn-engine/unicorn) kill the whole process with SIGILL the first time the block runs. The guest did nothing wrong. Unicorn's own JIT emits a reserved Arm64 instruction and then executes it.

I found it, traced it to the exact line, worked out how far it can be pushed (denial of service, not code execution — and why), and verified a fix by building Unicorn from source on an M4 and running it before and after.

## The instructions that crash it

| guest instruction | word |
|---|---|
| vqadd.s64 d0, d1, d2 | f2310012 |
| vqadd.u64 d0, d1, d2 | f3310012 |
| vqsub.s64 d0, d1, d2 | f2310212 |
| vqsub.u64 d0, d1, d2 | f3310212 |
| vshl.s64  d0, d1, d2 | f2320401 |
| vshl.u64  d0, d1, d2 | f3320401 |

The Q-register forms and a plain `vadd.i64 d` are fine. Thumb-2 forms of the same instructions crash too. x86_64 hosts are unaffected — this is aarch64 code generation.

## How I found it

I was diffing Unicorn against real M4 silicon: feed the same instruction word to the chip and to Unicorn, compare. The chip is the ground truth, and this machine is an M4, so its own execution is the reference — no separate hardware needed. Sweeping the FP/SIMD encoding space that way, these six are where Unicorn stops agreeing with the chip in the hardest way possible: it dies.

## Root cause

`tcg_out_vec_op()` in `qemu/tcg/aarch64/tcg-target.inc.c` emits the vector form of these ops with Q=0, size=3 — the `.1d` arrangement. For the saturating add/sub, the register shifts and the 64-bit compares there is no `.1d` vector form; it is reserved, and those ops have a separate scalar instruction instead. So the generator writes one reserved opcode into the code buffer and the CPU traps on it when the block runs.

This is the shape of the whole class of bug: one layer is wrong — the code generator picking the vector form at 64-bit — and because that layer emits host code for *every* 64-bit vector op routed through it, the mistake isn't one wrong value. It takes the whole process down. A wrong leaf gives you a wrong number; a wrong dispatch layer gives you a crash.

I confirmed what the fault actually is. The faulting host word is a reserved `.1d` opcode (e.g. `0ee28423` = ADD `.1d`, or `2ee18c62` = CMEQ `.1d`), and the signal's `si_addr` equals the fault PC. That is an undefined-instruction trap, not a bad data write. The instructions around it are all valid, so it is a single in-bounds opcode, not a buffer overrun.

## How bad is it

Denial of service, not code execution. Any guest that uses these instructions reliably kills the host process on aarch64, so anyone running untrusted guest code through Unicorn on an Arm host — sandboxes, fuzzers on Apple Silicon or Arm servers — can be crashed on purpose by the guest.

But it stops at a crash. The generator path can only change *which* opcode is emitted (the size field), not *where* or *how much* is written: it is always one 32-bit word, in bounds. The fault is the CPU refusing a reserved encoding (`si_addr == PC`), there is no out-of-bounds write and no attacker-controlled pointer to build on. So: reliable DoS, no path to RCE that I can see.

## The fix (verified from source)

This was fixed upstream in QEMU and never backported into Unicorn — the same story as unicorn issues #2430 and #2469. The commit:

> tcg/aarch64: Fix generation of "scalar" vector operations
> Richard Henderson, QEMU 6.0 — Fixes: 14e4c1e2355

It adds the 64-bit scalar AdvSIMD encodings and selects them in `tcg_out_vec_op()` when `is_scalar = !is_q && vece == MO_64`, instead of the reserved `.1d` form, for ADD/SUB, SQADD/UQADD/SQSUB/UQSUB, SSHL/USHL, NEG/ABS, the immediate shifts and the 64-bit compares.

I backported it (`unicorn_vqadd_scalar.patch`) and built Unicorn 2.1.4 from source on an aarch64 host (M4), `-DUNICORN_ARCH=arm`:

- before the patch: all six instructions die with SIGILL (exit 132).
- after the patch: they all run, and the results are correct, saturation included — vqadd.s64 INT64_MAX+1 stays INT64_MAX, vqadd.u64 UINT64_MAX+1 stays all-ones, vqsub.u64 0-1 is 0, vqsub.s64 INT64_MIN-1 stays INT64_MIN.
- no regression: vector-path ops like vqadd.s8 give byte-for-byte identical results before and after.

The first version of my patch only fixed the add/shift paths. Building and running it showed the crash just moved to a 64-bit CMEQ in the saturation sequence — so I extended it to the compare path too, and verified again. That step only existed because I actually compiled and ran it, instead of reasoning about it.

## Files

- `repro.py` — minimal reproducer (dies with SIGILL on an Arm host)
- `unicorn_vqadd_scalar.patch` — the backport, applies with `patch -p1` at the repo root

## Reported upstream

Filed as unicorn-engine/unicorn#2534: https://github.com/unicorn-engine/unicorn/issues/2534
