#!/usr/bin/env python3
"""
BER × K Sensitivity Analysis for PSO-Based IOLTS SRAM Scrambling Attack
========================================================================
Sweeps over:
  - BER values   : [0.05, 0.10, 0.20, 0.30, 0.40, 0.50]  (or via --ber_values)
  - Snapshots    : [1, 3, 5]                               (or via --snapshot_values)

A single fixed alpha is used for every run (--alpha, default 0.5).

For every (BER, K) pair the attack runs once and reports:
  - V mask bit recovery %   (address scrambling key)
  - DT mask bit recovery %  (data XOR key)
  - Combined mask bit recovery %
  - Image quality metrics (NMSE, PSNR, SSIM)

Per-(BER, K) result files go to results/ber<X>pct_k<Y>_a<A>_d<D>/
Cross-condition summary plots go to results/cross_condition_summary/

Usage:
  python pso_alpha_sensitivity.py [options]

Options:
  --addr_bits       INT      Address width in bits            (default: 16)
  --data_bits       INT      Data width in bits               (default: 16)
  --ber_values      FLOATS   Comma-separated BER list         (default: 0.05,0.1,0.2,0.3,0.4,0.5)
  --snapshot_values INTS     Comma-separated snapshot counts  (default: 1,3,5)
  --alpha           FLOAT    Fixed alpha for PSO fitness      (default: 0.5)
  --particles       INT      PSO particle count               (default: 1500)
  --iters           INT      PSO iteration count              (default: 1500)
  --refine_dt       INT      1=analytically refine DT         (default: 1)
"""

import argparse
import random
import re
import time
from itertools import product as iterproduct
from pathlib import Path
from typing import List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pyswarms as ps
from skimage.metrics import peak_signal_noise_ratio as psnr
from skimage.metrics import structural_similarity as ssim

# ═══════════════════════════════════════════════════════════════════════════════
# ARGUMENT PARSING
# ═══════════════════════════════════════════════════════════════════════════════
parser = argparse.ArgumentParser(
    description="BER × K Sensitivity Analysis — IOLTS PSO Attack"
)
parser.add_argument("--addr_bits",       type=int,   default=16)
parser.add_argument("--data_bits",       type=int,   default=16)
parser.add_argument("--ber_values",      type=str,   default="0.05,0.1,0.2,0.3,0.4,0.5",
                    help="Comma-separated BER values to sweep")
parser.add_argument("--snapshot_values", type=str,   default="1,3,5",
                    help="Comma-separated snapshot counts to sweep (must be odd)")
parser.add_argument("--alpha",           type=float, default=0.5,
                    help="Fixed alpha for PSO fitness function (default: 0.5)")
parser.add_argument("--particles",       type=int,   default=1500)
parser.add_argument("--iters",           type=int,   default=1500)
parser.add_argument("--refine_dt",       type=int,   default=1)
args = parser.parse_args()

ADDR_BITS  = args.addr_bits
DATA_BITS  = args.data_bits
N_PARTICLES= args.particles
PSO_ITERS  = args.iters
REFINE_DT  = bool(args.refine_dt)
ALPHA      = args.alpha

def _parse_float_list(s):
    return [float(x.strip()) for x in s.split(",") if x.strip()]

def _parse_int_list(s):
    return [int(x.strip()) for x in s.split(",") if x.strip()]

BER_VALUES      = _parse_float_list(args.ber_values)
SNAPSHOT_VALUES = _parse_int_list(args.snapshot_values)

# Validate
if not (0.0 <= ALPHA <= 1.0):
    raise ValueError(f"--alpha must be in [0.0, 1.0], got {ALPHA}")
for ber in BER_VALUES:
    if not (0.0 <= ber <= 0.50):
        raise ValueError(f"--ber_values: each BER must be in [0.0, 0.50], got {ber}")
for k in SNAPSHOT_VALUES:
    if k < 1:
        raise ValueError(f"--snapshot_values: each K must be >= 1, got {k}")
    if k % 2 == 0:
        raise ValueError(f"--snapshot_values: each K must be odd, got {k}")
if not (1 <= ADDR_BITS <= 128):
    raise ValueError(f"--addr_bits must be in [1, 128]")
if not (1 <= DATA_BITS <= 128):
    raise ValueError(f"--data_bits must be in [1, 128]")

PSO_OPTIONS = {"c1": 1.5, "c2": 1.5, "w": 0.7, "k": 40, "p": 2}
DIM         = ADDR_BITS + DATA_BITS

CROSS_DIR = Path("results") / "cross_condition_summary"
CROSS_DIR.mkdir(parents=True, exist_ok=True)
ATTACK_FILE = "spider_image_mem.txt"

print("=" * 72)
print("  BER × K  SENSITIVITY ANALYSIS — IOLTS PSO ATTACK")
print("=" * 72)
print(f"  ADDR_BITS      = {ADDR_BITS}")
print(f"  DATA_BITS      = {DATA_BITS}")
print(f"  ALPHA (fixed)  = {ALPHA}")
print(f"  BER_VALUES     = {BER_VALUES}")
print(f"  SNAPSHOT_VALUES= {SNAPSHOT_VALUES}")
print(f"  N_PARTICLES    = {N_PARTICLES}")
print(f"  PSO_ITERS      = {PSO_ITERS}")
print(f"  DIM            = {DIM}")
print(f"  CROSS OUT DIR  = {CROSS_DIR}")
print("=" * 72)

# ═══════════════════════════════════════════════════════════════════════════════
# DTYPE STRATEGY
# ═══════════════════════════════════════════════════════════════════════════════
_NATIVE_WIDTHS = {8, 16, 32, 64}

def _make_dtype_info(bits: int):
    mask = (1 << bits) - 1
    if bits in _NATIVE_WIDTHS:
        return True, np.dtype(f"<u{bits//8}"), mask
    return False, None, mask

ADDR_NATIVE, ADDR_NP_DTYPE, ADDR_MASK = _make_dtype_info(ADDR_BITS)
DATA_NATIVE, DATA_NP_DTYPE, DATA_MASK = _make_dtype_info(DATA_BITS)
ADDR_WORD_BYTES = (ADDR_BITS + 7) // 8
DATA_WORD_BYTES = (DATA_BITS + 7) // 8
ADDR_HEX_DIGITS = ADDR_WORD_BYTES * 2
DATA_HEX_DIGITS = DATA_WORD_BYTES * 2

def _empty_data_array(n):
    if DATA_NATIVE:
        return np.zeros(n, dtype=DATA_NP_DTYPE)
    a = np.empty(n, dtype=object); a[:] = 0; return a

def _empty_addr_array(n):
    if ADDR_NATIVE:
        return np.zeros(n, dtype=ADDR_NP_DTYPE)
    a = np.empty(n, dtype=object); a[:] = 0; return a

def _arange_addr(n):
    if ADDR_NATIVE:
        return np.arange(n, dtype=ADDR_NP_DTYPE)
    a = np.empty(n, dtype=object)
    for i in range(n): a[i] = i & ADDR_MASK
    return a

def _word_xor_addr(a, scalar):
    scalar = int(scalar) & ADDR_MASK
    if ADDR_NATIVE:
        return (a ^ ADDR_NP_DTYPE.type(scalar)).astype(ADDR_NP_DTYPE)
    out = np.empty(len(a), dtype=object)
    for i in range(len(a)): out[i] = (int(a[i]) ^ scalar) & ADDR_MASK
    return out

def _word_xor_data(a, scalar):
    scalar = int(scalar) & DATA_MASK
    if DATA_NATIVE:
        return (a ^ DATA_NP_DTYPE.type(scalar)).astype(DATA_NP_DTYPE)
    out = np.empty(len(a), dtype=object)
    for i in range(len(a)): out[i] = (int(a[i]) ^ scalar) & DATA_MASK
    return out

def _addr_to_uint64(a):
    if ADDR_NATIVE:
        return a.astype(np.uint64)
    out = np.empty(len(a), dtype=np.uint64)
    for i in range(len(a)): out[i] = int(a[i]) & 0xFFFF_FFFF_FFFF_FFFF
    return out

# ═══════════════════════════════════════════════════════════════════════════════
# SERIALISATION
# ═══════════════════════════════════════════════════════════════════════════════
def word_to_bytes_le(word, nbytes):
    return int(word).to_bytes(nbytes, byteorder="little")

def words_array_to_bytearray(word_arr, word_bytes):
    n   = len(word_arr)
    out = np.empty(n * word_bytes, dtype=np.uint8)
    if DATA_NATIVE and word_bytes == DATA_WORD_BYTES and word_arr.dtype == DATA_NP_DTYPE:
        out[:] = np.frombuffer(word_arr.astype(DATA_NP_DTYPE, copy=False).tobytes(), dtype=np.uint8)
    elif ADDR_NATIVE and word_bytes == ADDR_WORD_BYTES and word_arr.dtype == ADDR_NP_DTYPE:
        out[:] = np.frombuffer(word_arr.astype(ADDR_NP_DTYPE, copy=False).tobytes(), dtype=np.uint8)
    else:
        for i, w in enumerate(word_arr):
            b = word_to_bytes_le(int(w) & DATA_MASK, word_bytes)
            out[i*word_bytes:(i+1)*word_bytes] = np.frombuffer(b, dtype=np.uint8)
    return out

def bytearray_to_words_data(byte_arr):
    ba  = np.asarray(byte_arr, dtype=np.uint8)
    rem = len(ba) % DATA_WORD_BYTES
    if rem:
        ba = np.concatenate([ba, np.zeros(DATA_WORD_BYTES - rem, dtype=np.uint8)])
    n = len(ba) // DATA_WORD_BYTES
    if DATA_NATIVE:
        return np.frombuffer(ba.tobytes(), dtype=DATA_NP_DTYPE).copy()
    out = np.empty(n, dtype=object)
    for i in range(n):
        out[i] = int.from_bytes(
            ba[i*DATA_WORD_BYTES:(i+1)*DATA_WORD_BYTES].tobytes(),
            byteorder="little"
        ) & DATA_MASK
    return out

def words_data_to_bytes(word_arr):
    return words_array_to_bytearray(word_arr, DATA_WORD_BYTES)

# ═══════════════════════════════════════════════════════════════════════════════
# DERIVED CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════════
SEED             = random.randint(40, 500)
IMAGE_SIZE_BYTES = 8192
MEM_WORDS        = 1 << ADDR_BITS
IMAGE_WORDS      = IMAGE_SIZE_BYTES // DATA_WORD_BYTES
TRNGA_PARTS      = 4
TRNGD_PARTS      = 4

# ═══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════════════════
def load_hex_bytes(path: str, expected_size: Optional[int] = None) -> np.ndarray:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"{path} not found.")
    hex_chars = set("0123456789abcdefABCDEF")
    out = []
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line: continue
        if "//" in line:
            line = line.split("//", 1)[0].strip()
            if not line: continue
        for tok in re.split(r"[,\s]+", line):
            if not tok: continue
            tok2 = tok[2:] if tok.startswith(("0x", "0X")) else tok
            if all(c in hex_chars for c in tok2) and tok2:
                if len(tok2) % 2 == 0 and len(tok2) >= 2:
                    for i in range(0, len(tok2), 2):
                        try: out.append(int(tok2[i:i+2], 16) & 0xFF)
                        except ValueError: pass
                    continue
                try: out.append(int(tok2, 16) & 0xFF); continue
                except ValueError: continue
            else:
                try: out.append(int(tok, 16) & 0xFF)
                except Exception: continue
    if expected_size is not None:
        if len(out) < expected_size: out.extend([0] * (expected_size - len(out)))
        elif len(out) > expected_size: out = out[:expected_size]
    return np.array(out, dtype=np.uint8)

def random_int_words(rng, count, bits):
    mask = (1 << bits) - 1
    words = []
    for _ in range(count):
        val, remaining = 0, bits
        while remaining > 0:
            chunk = min(remaining, 64)
            val = (val << chunk) | int(rng.integers(0, 1 << chunk, dtype=np.uint64))
            remaining -= chunk
        words.append(val & mask)
    return words

def fold_ints_to_mask(int_list, bits):
    mask, acc = (1 << bits) - 1, 0
    for v in int_list: acc ^= int(v)
    return acc & mask

def scramble_addrs(addrs, v_mask):
    return _word_xor_addr(addrs, v_mask)

def encode_store_words_to_memory(plain_words, v_mask, data_mask):
    addrs   = _arange_addr(len(plain_words))
    mapped  = scramble_addrs(addrs, v_mask)
    mem     = _empty_data_array(MEM_WORDS)
    mem_idx = (_addr_to_uint64(mapped) % np.uint64(MEM_WORDS)).astype(np.intp)
    enc     = _word_xor_data(plain_words, data_mask)
    for i in range(len(mem_idx)):
        mem[mem_idx[i]] = enc[i]
    return mem

def decode_memory(mem_words, v_mask, data_mask, logical_words=None):
    if logical_words is None: logical_words = IMAGE_WORDS
    addrs   = _arange_addr(logical_words)
    mapped  = scramble_addrs(addrs, v_mask)
    mem_idx = (_addr_to_uint64(mapped) % np.uint64(MEM_WORDS)).astype(np.intp)
    raw     = np.empty(logical_words, dtype=mem_words.dtype)
    for i in range(logical_words):
        raw[i] = mem_words[mem_idx[i]]
    return _word_xor_data(raw, data_mask)

def add_bit_errors(word_mem, ber, rng):
    noisy_bytes = words_data_to_bytes(word_mem)
    total_bits  = noisy_bytes.size * 8
    n_flip      = max(0, min(int(round(ber * total_bits)), total_bits))
    if n_flip == 0:
        return bytearray_to_words_data(noisy_bytes)
    seen = set()
    while len(seen) < n_flip:
        needed = n_flip - len(seen)
        batch  = rng.integers(0, total_bits, size=needed * 2, dtype=np.int64)
        for b in batch:
            seen.add(int(b))
            if len(seen) == n_flip: break
    for bit_pos in seen:
        noisy_bytes[bit_pos >> 3] ^= (1 << (bit_pos & 7))
    return bytearray_to_words_data(noisy_bytes)

def normalized_mse(a, b):
    diff = (a.astype(np.int64) - b.astype(np.int64)).astype(np.float64)
    return float((diff * diff).mean() / 255.0 ** 2)

def image_metrics(decoded_b, ref_b):
    nmse = normalized_mse(decoded_b, ref_b)
    try:    psnr_v = float(psnr(ref_b, decoded_b, data_range=255))
    except: psnr_v = float("nan")
    try:    ssim_v = float(ssim(ref_b, decoded_b, data_range=255))
    except: ssim_v = float("nan")
    exact = int((decoded_b == ref_b).sum())
    return dict(nmse=nmse, psnr=psnr_v, ssim=ssim_v, exact=exact,
                total=len(ref_b), pct=100 * exact / len(ref_b))

def bits_to_effective_masks(bits):
    b      = np.asarray(bits, dtype=np.uint8)
    v_mask = 0
    for i, bv in enumerate(b[:ADDR_BITS]):
        if bv: v_mask |= (1 << i)
    v_mask &= ADDR_MASK
    dt_mask = 0
    for i, bv in enumerate(b[ADDR_BITS:ADDR_BITS + DATA_BITS]):
        if bv: dt_mask |= (1 << i)
    dt_mask &= DATA_MASK
    return v_mask, dt_mask

def refine_dt_mask_from_snapshots(snapshots, plain_words, v_mask, fallback):
    mapped  = scramble_addrs(_arange_addr(IMAGE_WORDS), v_mask)
    mem_idx = (_addr_to_uint64(mapped) % np.uint64(MEM_WORDS)).astype(np.intp)
    K       = len(snapshots)
    refined = 0
    for bit in range(DATA_BITS):
        ones = 0
        for snap in snapshots:
            for i in range(IMAGE_WORDS):
                if ((int(snap[mem_idx[i]]) ^ int(plain_words[i])) >> bit) & 1:
                    ones += 1
        zeros   = K * IMAGE_WORDS - ones
        bit_val = 1 if ones > zeros else (0 if zeros > ones else (int(fallback) >> bit) & 1)
        refined |= (bit_val << bit)
    return refined & DATA_MASK

# ═══════════════════════════════════════════════════════════════════════════════
# FITNESS FUNCTION
# ═══════════════════════════════════════════════════════════════════════════════
def make_combined_fitness(snap_mem_list, gold_bits, gold_bytes,
                          sample_addr_u64, alpha):
    K            = len(snap_mem_list)
    n_bits       = int(gold_bits.shape[0])
    norm         = float(K * n_bits)
    gold_bits_u8 = gold_bits.astype(np.uint8)

    def fitness(particles: np.ndarray) -> np.ndarray:
        n_part = particles.shape[0]
        scores = np.empty(n_part, dtype=np.float64)
        for p_idx in range(n_part):
            v_mask_i, dt_mask_i = bits_to_effective_masks(particles[p_idx])
            vm64       = np.uint64(v_mask_i & 0xFFFF_FFFF_FFFF_FFFF)
            mapped_u64 = (sample_addr_u64 ^ vm64) % np.uint64(MEM_WORDS)
            phys_idx   = mapped_u64.astype(np.intp)

            nmse_term = 0.0
            if alpha < 1.0:
                raw0      = snap_mem_list[0][phys_idx]
                dec0      = words_data_to_bytes(_word_xor_data(raw0, dt_mask_i))
                diff      = (dec0.astype(np.int32) - gold_bytes.astype(np.int32)).astype(np.float64)
                nmse_term = float((diff * diff).mean()) / 255.0 ** 2

            whd_term = 0.0
            if alpha > 0.0:
                snap_bits_matrix = np.empty((K, n_bits), dtype=np.uint8)
                for k in range(K):
                    raw_k = snap_mem_list[k][phys_idx]
                    dec_k = words_data_to_bytes(_word_xor_data(raw_k, dt_mask_i))
                    snap_bits_matrix[k] = np.unpackbits(dec_k)[:n_bits]
                ones_count    = snap_bits_matrix.sum(axis=0)
                majority_bits = (ones_count >= (K - ones_count)).astype(np.uint8)
                agree         = np.where(majority_bits == 1, ones_count, K - ones_count)
                error_mask    = (majority_bits != gold_bits_u8).astype(np.float64)
                whd_term      = float(np.dot(agree.astype(np.float64), error_mask)) / norm

            scores[p_idx] = (1.0 - alpha) * nmse_term + alpha * whd_term
        return scores

    return fitness

# ═══════════════════════════════════════════════════════════════════════════════
# ONE-TIME SETUP: keys and image
# ═══════════════════════════════════════════════════════════════════════════════
rng          = np.random.default_rng(SEED)
V_TRUE_PARTS = random_int_words(rng, TRNGA_PARTS, ADDR_BITS)
D_TRUE_WORDS = random_int_words(rng, TRNGD_PARTS, DATA_BITS)
V_MASK_TRUE  = fold_ints_to_mask(V_TRUE_PARTS, ADDR_BITS)
DT_MASK_TRUE = fold_ints_to_mask(D_TRUE_WORDS, DATA_BITS)

print(f"\n  True V mask  : {V_MASK_TRUE:#0{ADDR_HEX_DIGITS + 2}x}")
print(f"  True DT mask : {DT_MASK_TRUE:#0{DATA_HEX_DIGITS + 2}x}\n")

spider_bytes = load_hex_bytes(ATTACK_FILE, IMAGE_SIZE_BYTES)
spider_words = bytearray_to_words_data(spider_bytes)
print(f"[Setup] {len(spider_words)} x {DATA_BITS}-bit words loaded from '{ATTACK_FILE}'")

mem_encoded = encode_store_words_to_memory(spider_words, V_MASK_TRUE, DT_MASK_TRUE)

# Sample addresses (shared across ALL runs)
N_SAMPLE_ADDRS   = min(IMAGE_WORDS, 1024 * max(SNAPSHOT_VALUES))
rng_sample       = np.random.default_rng(SEED + 1)
sample_addrs_idx = rng_sample.choice(IMAGE_WORDS,
                                      size=min(N_SAMPLE_ADDRS, IMAGE_WORDS),
                                      replace=False)
sample_addrs = _empty_addr_array(len(sample_addrs_idx))
for i, v in enumerate(sample_addrs_idx):
    if ADDR_NATIVE:
        sample_addrs[i] = ADDR_NP_DTYPE.type(v)
    else:
        sample_addrs[i] = int(v) & ADDR_MASK

gold_bytes_sample = words_data_to_bytes(spider_words[sample_addrs_idx.astype(np.intp)])
gold_bits_sample  = np.unpackbits(gold_bytes_sample).astype(np.float32)
sample_addr_u64   = _addr_to_uint64(sample_addrs)

print(f"[Setup] Sample addresses : {len(sample_addrs)}")
print(f"[Setup] PSO dim={DIM}  particles={N_PARTICLES}  iters={PSO_ITERS}\n")

# ═══════════════════════════════════════════════════════════════════════════════
# PRE-GENERATE ALL SNAPSHOTS
# Generate MAX_K snapshots per BER so K=1/3/5 all share the same prefix.
# ═══════════════════════════════════════════════════════════════════════════════
MAX_K        = max(SNAPSHOT_VALUES)
enc_flat     = words_data_to_bytes(mem_encoded)
all_snapshots: dict = {}  # ber → list of MAX_K snapshot arrays

print("[Setup] Pre-generating snapshots for all BER values …")
for ber in BER_VALUES:
    snaps = []
    for k in range(MAX_K):
        snap_k = add_bit_errors(mem_encoded, ber,
                                np.random.default_rng(SEED + 7 + k + int(ber * 1000)))
        snaps.append(snap_k)
    all_snapshots[ber] = snaps
    actual_bers = []
    for snap in snaps:
        sb     = words_data_to_bytes(snap)
        flips  = int(np.sum(np.unpackbits(sb) != np.unpackbits(enc_flat)))
        actual_bers.append(flips / (enc_flat.size * 8))
    print(f"  BER={ber:.2f}: actual BERs = "
          f"{', '.join(f'{b:.3%}' for b in actual_bers)}")
print()

# ═══════════════════════════════════════════════════════════════════════════════
# MAIN SWEEP  —  BER × K
# ═══════════════════════════════════════════════════════════════════════════════
# all_records[ber][n_snap] = single result dict
all_records: dict = {}

total_conditions = len(BER_VALUES) * len(SNAPSHOT_VALUES)
run_idx          = 0
grand_start      = time.time()

for ber, n_snap in iterproduct(BER_VALUES, SNAPSHOT_VALUES):
    run_idx  += 1
    snapshots = all_snapshots[ber][:n_snap]

    cond_label = f"BER={ber:.2f}  K={n_snap}"
    cond_dir   = (
        Path("results")
        / f"ber{int(ber*100)}pct_k{n_snap}_a{ADDR_BITS}_d{DATA_BITS}"
    )
    cond_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*72}")
    print(f"  [{run_idx}/{total_conditions}]  {cond_label}  (alpha={ALPHA:.2f})")
    print(f"{'='*72}")

    t0 = time.time()

    fitness_fn = make_combined_fitness(
        snap_mem_list   = snapshots,
        gold_bits       = gold_bits_sample,
        gold_bytes      = gold_bytes_sample,
        sample_addr_u64 = sample_addr_u64,
        alpha           = ALPHA,
    )

    optimizer = ps.discrete.binary.BinaryPSO(
        n_particles=N_PARTICLES, dimensions=DIM, options=PSO_OPTIONS
    )
    cost, best_pos = optimizer.optimize(fitness_fn, iters=PSO_ITERS, verbose=False)

    V_REC, DT_MASK_REC_INIT = bits_to_effective_masks(best_pos)
    DT_MASK_REC = DT_MASK_REC_INIT
    if REFINE_DT:
        DT_MASK_REC = refine_dt_mask_from_snapshots(
            snapshots, spider_words, V_REC, DT_MASK_REC_INIT
        )

    # Mask recovery metrics
    v_bitdiff    = bin(int(V_MASK_TRUE) ^ int(V_REC)).count("1")
    dt_bitdiff   = bin(int(DT_MASK_TRUE) ^ int(DT_MASK_REC)).count("1")
    v_pct        = 100.0 * (ADDR_BITS - v_bitdiff)  / ADDR_BITS
    dt_pct       = 100.0 * (DATA_BITS - dt_bitdiff) / DATA_BITS
    combined_pct = 100.0 * (ADDR_BITS + DATA_BITS - v_bitdiff - dt_bitdiff) / (ADDR_BITS + DATA_BITS)

    logical_addrs = _arange_addr(IMAGE_WORDS)
    s_true = (_addr_to_uint64(scramble_addrs(logical_addrs, V_MASK_TRUE)) % np.uint64(MEM_WORDS))
    s_rec  = (_addr_to_uint64(scramble_addrs(logical_addrs, V_REC))       % np.uint64(MEM_WORDS))
    addr_hits = int((s_true == s_rec).sum())
    addr_pct  = 100.0 * addr_hits / IMAGE_WORDS

    dec_clean = words_data_to_bytes(decode_memory(mem_encoded, V_REC, DT_MASK_REC))
    m = image_metrics(dec_clean, spider_bytes)

    elapsed = time.time() - t0

    rec = dict(
        ber=ber, n_snap=n_snap,
        cost=float(cost),
        v_mask_true=V_MASK_TRUE,  v_mask_rec=V_REC,
        v_bitdiff=v_bitdiff,      v_pct=v_pct,
        dt_mask_true=DT_MASK_TRUE, dt_mask_rec=DT_MASK_REC,
        dt_bitdiff=dt_bitdiff,    dt_pct=dt_pct,
        combined_pct=combined_pct,
        addr_hits=addr_hits,      addr_pct=addr_pct,
        nmse=m["nmse"],  psnr=m["psnr"],  ssim=m["ssim"],
        exact_bytes=m["exact"],   exact_pct=m["pct"],
        elapsed_s=elapsed,
    )
    all_records.setdefault(ber, {})[n_snap] = rec

    print(f"  cost={cost:.5f} | V={v_pct:.1f}% ({v_bitdiff}/{ADDR_BITS} wrong) | "
          f"DT={dt_pct:.1f}% ({dt_bitdiff}/{DATA_BITS} wrong) | "
          f"Combined={combined_pct:.1f}% | Addr={addr_pct:.1f}% | "
          f"NMSE={m['nmse']:.5f} | PSNR={m['psnr']:.1f}dB | SSIM={m['ssim']:.4f} | "
          f"t={elapsed:.0f}s")

    # ── Per-condition results text ────────────────────────────────────────────
    with open(cond_dir / "results.txt", "w") as f:
        f.write(
            f"BER × K Attack Result — IOLTS PSO\n"
            f"{'='*60}\n"
            f"BER={ber:.3f}  K={n_snap}  alpha={ALPHA:.2f}\n"
            f"{ADDR_BITS}-bit addr / {DATA_BITS}-bit data  |  "
            f"P={N_PARTICLES}  I={PSO_ITERS}  Seed={SEED}\n"
            f"True V mask  : {V_MASK_TRUE:#0{ADDR_HEX_DIGITS+2}x}\n"
            f"True DT mask : {DT_MASK_TRUE:#0{DATA_HEX_DIGITS+2}x}\n\n"
            f"Rec  V mask  : {V_REC:#0{ADDR_HEX_DIGITS+2}x}  "
            f"({v_bitdiff}/{ADDR_BITS} wrong bits, {v_pct:.2f}% correct)\n"
            f"Rec  DT mask : {DT_MASK_REC:#0{DATA_HEX_DIGITS+2}x}  "
            f"({dt_bitdiff}/{DATA_BITS} wrong bits, {dt_pct:.2f}% correct)\n\n"
            f"Combined recovery : {combined_pct:.2f}%\n"
            f"Address mapping   : {addr_hits}/{IMAGE_WORDS} hits ({addr_pct:.2f}%)\n"
            f"NMSE  : {m['nmse']:.6f}\n"
            f"PSNR  : {m['psnr']:.2f} dB\n"
            f"SSIM  : {m['ssim']:.4f}\n"
            f"Exact bytes: {m['exact']}/{IMAGE_SIZE_BYTES} ({m['pct']:.1f}%)\n"
            f"PSO cost   : {cost:.8f}\n"
            f"Time       : {elapsed:.1f} s\n"
        )
    print(f"  [Saved] {cond_dir / 'results.txt'}")

total_time = time.time() - grand_start
print(f"\n[Done] Sweep complete in {total_time:.0f} s  ({total_time/60:.1f} min)")

# ═══════════════════════════════════════════════════════════════════════════════
# CROSS-CONDITION SUMMARY PLOTS
# ═══════════════════════════════════════════════════════════════════════════════
print("\n[Cross-condition] Generating summary plots …")

COLORS_BER = plt.cm.plasma(np.linspace(0.1, 0.9, len(BER_VALUES)))
MARKERS_K  = ["o", "s", "D", "^", "v", "P"][:len(SNAPSHOT_VALUES)]
LSTYLES_K  = ["-", "--", "-."][:len(SNAPSHOT_VALUES)]

# ── 1. Combined recovery % vs BER — one line per K ───────────────────────────
fig, ax = plt.subplots(figsize=(10, 6))
for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
    combined_pcts = [all_records[ber][n_snap]["combined_pct"] for ber in BER_VALUES]
    ax.plot(BER_VALUES, combined_pcts,
            marker=MARKERS_K[k_idx], linestyle=LSTYLES_K[k_idx],
            lw=2.2, ms=8, label=f"K={n_snap}")
    for x, y in zip(BER_VALUES, combined_pcts):
        ax.annotate(f"{y:.1f}%", (x, y), textcoords="offset points",
                    xytext=(0, 7), ha="center", fontsize=7.5)
ax.set_xlabel("Bit Error Rate (BER)", fontsize=12)
ax.set_ylabel("Combined Mask Bits Recovered (%)", fontsize=12)
ax.set_title(f"Key Recovery vs BER  |  alpha={ALPHA:.2f}  {ADDR_BITS}×{DATA_BITS}-bit",
             fontsize=13, fontweight="bold")
ax.set_ylim(0, 110)
ax.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=0))
ax.legend(fontsize=11); ax.grid(True, alpha=0.3)
fig.tight_layout()
fig.savefig(CROSS_DIR / "combined_recovery_vs_ber.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'combined_recovery_vs_ber.png'}")

# ── 2. Combined recovery % vs K — one line per BER ───────────────────────────
fig, ax = plt.subplots(figsize=(9, 6))
for b_idx, ber in enumerate(BER_VALUES):
    combined_pcts = [all_records[ber][n_snap]["combined_pct"] for n_snap in SNAPSHOT_VALUES]
    ax.plot(SNAPSHOT_VALUES, combined_pcts,
            marker="o", lw=2.2, ms=8,
            color=COLORS_BER[b_idx], label=f"BER={ber:.2f}")
    for x, y in zip(SNAPSHOT_VALUES, combined_pcts):
        ax.annotate(f"{y:.1f}%", (x, y), textcoords="offset points",
                    xytext=(0, 7), ha="center", fontsize=7.5)
ax.set_xlabel("Number of Snapshots (K)", fontsize=12)
ax.set_ylabel("Combined Mask Bits Recovered (%)", fontsize=12)
ax.set_title(f"Key Recovery vs Snapshots  |  alpha={ALPHA:.2f}  {ADDR_BITS}×{DATA_BITS}-bit",
             fontsize=13, fontweight="bold")
ax.set_xticks(SNAPSHOT_VALUES); ax.set_ylim(0, 110)
ax.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=0))
ax.legend(fontsize=10); ax.grid(True, alpha=0.3)
fig.tight_layout()
fig.savefig(CROSS_DIR / "combined_recovery_vs_snapshots.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'combined_recovery_vs_snapshots.png'}")

# ── 3. PSNR vs BER — one line per K ──────────────────────────────────────────
fig, ax = plt.subplots(figsize=(10, 6))
for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
    psnr_vals = [all_records[ber][n_snap]["psnr"] for ber in BER_VALUES]
    ax.plot(BER_VALUES, psnr_vals,
            marker=MARKERS_K[k_idx], linestyle=LSTYLES_K[k_idx],
            lw=2.2, ms=8, label=f"K={n_snap}")
    for x, y in zip(BER_VALUES, psnr_vals):
        if not np.isnan(y):
            ax.annotate(f"{y:.1f}", (x, y), textcoords="offset points",
                        xytext=(0, 7), ha="center", fontsize=7.5)
ax.set_xlabel("Bit Error Rate (BER)", fontsize=12)
ax.set_ylabel("PSNR (dB)", fontsize=12)
ax.set_title(f"PSNR vs BER  |  alpha={ALPHA:.2f}  {ADDR_BITS}×{DATA_BITS}-bit",
             fontsize=13, fontweight="bold")
ax.legend(fontsize=11); ax.grid(True, alpha=0.3)
fig.tight_layout()
fig.savefig(CROSS_DIR / "psnr_vs_ber.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'psnr_vs_ber.png'}")

# ── 4. NMSE vs BER — one line per K ──────────────────────────────────────────
fig, ax = plt.subplots(figsize=(10, 6))
for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
    nmse_vals = [all_records[ber][n_snap]["nmse"] for ber in BER_VALUES]
    ax.plot(BER_VALUES, nmse_vals,
            marker=MARKERS_K[k_idx], linestyle=LSTYLES_K[k_idx],
            lw=2.2, ms=8, label=f"K={n_snap}")
ax.set_xlabel("Bit Error Rate (BER)", fontsize=12)
ax.set_ylabel("NMSE", fontsize=12)
ax.set_title(f"NMSE vs BER  (lower = better)  |  alpha={ALPHA:.2f}",
             fontsize=13, fontweight="bold")
ax.legend(fontsize=11); ax.grid(True, alpha=0.3)
fig.tight_layout()
fig.savefig(CROSS_DIR / "nmse_vs_ber.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'nmse_vs_ber.png'}")

# ── 5. V mask % vs BER — one line per K ──────────────────────────────────────
fig, axes = plt.subplots(1, 2, figsize=(14, 6))
for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
    v_pcts  = [all_records[ber][n_snap]["v_pct"]  for ber in BER_VALUES]
    dt_pcts = [all_records[ber][n_snap]["dt_pct"] for ber in BER_VALUES]
    axes[0].plot(BER_VALUES, v_pcts,  marker=MARKERS_K[k_idx],
                 linestyle=LSTYLES_K[k_idx], lw=2.2, ms=8, label=f"K={n_snap}")
    axes[1].plot(BER_VALUES, dt_pcts, marker=MARKERS_K[k_idx],
                 linestyle=LSTYLES_K[k_idx], lw=2.2, ms=8, label=f"K={n_snap}")
for ax_i, title in enumerate(["V mask (addr) Recovery %", "DT mask (data) Recovery %"]):
    axes[ax_i].set_xlabel("Bit Error Rate (BER)", fontsize=11)
    axes[ax_i].set_ylabel("Correct bits (%)", fontsize=11)
    axes[ax_i].set_title(title, fontsize=11, fontweight="bold")
    axes[ax_i].set_ylim(0, 110)
    axes[ax_i].yaxis.set_major_formatter(mticker.PercentFormatter(decimals=0))
    axes[ax_i].legend(fontsize=10); axes[ax_i].grid(True, alpha=0.3)
fig.suptitle(f"Individual Mask Recovery vs BER  |  alpha={ALPHA:.2f}  "
             f"{ADDR_BITS}×{DATA_BITS}-bit", fontsize=13, fontweight="bold")
fig.tight_layout()
fig.savefig(CROSS_DIR / "mask_recovery_vs_ber.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'mask_recovery_vs_ber.png'}")

# ── 6. Heatmaps: rows=BER, cols=K ────────────────────────────────────────────
heatmap_specs = [
    ("combined_pct", "Combined Key Recovery (%)", "heatmap_combined_pct.png", "RdYlGn",  False),
    ("psnr",         "PSNR (dB)",                 "heatmap_psnr.png",         "RdYlGn",  False),
    ("nmse",         "NMSE",                      "heatmap_nmse.png",         "RdYlGn_r",True),
    ("ssim",         "SSIM",                      "heatmap_ssim.png",         "RdYlGn",  False),
]
for metric_key, metric_label, fname, cmap, lower_better in heatmap_specs:
    matrix = np.full((len(BER_VALUES), len(SNAPSHOT_VALUES)), np.nan)
    for b_idx, ber in enumerate(BER_VALUES):
        for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
            v = all_records[ber][n_snap][metric_key]
            if not np.isnan(v):
                matrix[b_idx, k_idx] = v
    fig, ax = plt.subplots(figsize=(7, 5))
    im = ax.imshow(matrix, aspect="auto", cmap=cmap)
    plt.colorbar(im, ax=ax, label=metric_label)
    ax.set_xticks(range(len(SNAPSHOT_VALUES)))
    ax.set_xticklabels([f"K={k}" for k in SNAPSHOT_VALUES])
    ax.set_yticks(range(len(BER_VALUES)))
    ax.set_yticklabels([f"BER={b:.2f}" for b in BER_VALUES])
    for b_idx in range(len(BER_VALUES)):
        for k_idx in range(len(SNAPSHOT_VALUES)):
            val = matrix[b_idx, k_idx]
            txt = f"{val:.2f}" if not np.isnan(val) else "N/A"
            norm_val = im.norm(val) if not np.isnan(val) else 0.5
            ax.text(k_idx, b_idx, txt, ha="center", va="center",
                    fontsize=10, fontweight="bold",
                    color="black" if 0.3 < norm_val < 0.8 else "white")
    best_note = "lower=better" if lower_better else "higher=better"
    ax.set_title(f"{metric_label}  ({best_note})\nalpha={ALPHA:.2f}  "
                 f"{ADDR_BITS}×{DATA_BITS}-bit  P={N_PARTICLES}  I={PSO_ITERS}",
                 fontsize=11, fontweight="bold")
    ax.set_xlabel("Number of Snapshots (K)")
    ax.set_ylabel("Bit Error Rate")
    fig.tight_layout()
    fig.savefig(CROSS_DIR / fname, dpi=150)
    plt.close(fig)
    print(f"  {CROSS_DIR / fname}")

# ── 7. 2×2 summary panel ─────────────────────────────────────────────────────
fig, axes4 = plt.subplots(2, 2, figsize=(14, 10))
panel_specs = [
    (axes4[0, 0], "combined_pct", "Combined Key Recovery (%)", "RdYlGn",  False),
    (axes4[0, 1], "psnr",         "PSNR (dB)",                 "RdYlGn",  False),
    (axes4[1, 0], "nmse",         "NMSE",                      "RdYlGn_r",True),
    (axes4[1, 1], "ssim",         "SSIM",                      "RdYlGn",  False),
]
for ax_p, metric_key, metric_label, cmap, lower_better in panel_specs:
    matrix = np.full((len(BER_VALUES), len(SNAPSHOT_VALUES)), np.nan)
    for b_idx, ber in enumerate(BER_VALUES):
        for k_idx, n_snap in enumerate(SNAPSHOT_VALUES):
            v = all_records[ber][n_snap][metric_key]
            if not np.isnan(v):
                matrix[b_idx, k_idx] = v
    im = ax_p.imshow(matrix, aspect="auto", cmap=cmap)
    plt.colorbar(im, ax=ax_p, label=metric_label, shrink=0.85)
    ax_p.set_xticks(range(len(SNAPSHOT_VALUES)))
    ax_p.set_xticklabels([f"K={k}" for k in SNAPSHOT_VALUES])
    ax_p.set_yticks(range(len(BER_VALUES)))
    ax_p.set_yticklabels([f"{b:.2f}" for b in BER_VALUES])
    for b_idx in range(len(BER_VALUES)):
        for k_idx in range(len(SNAPSHOT_VALUES)):
            val = matrix[b_idx, k_idx]
            txt = f"{val:.1f}" if not np.isnan(val) else "N/A"
            norm_val = im.norm(val) if not np.isnan(val) else 0.5
            ax_p.text(k_idx, b_idx, txt, ha="center", va="center",
                      fontsize=9, fontweight="bold",
                      color="black" if 0.3 < norm_val < 0.8 else "white")
    ax_p.set_title(metric_label, fontsize=11, fontweight="bold")
    ax_p.set_xlabel("K (snapshots)"); ax_p.set_ylabel("BER")
fig.suptitle(f"Summary Heatmaps  |  alpha={ALPHA:.2f}  {ADDR_BITS}×{DATA_BITS}-bit  "
             f"P={N_PARTICLES}  I={PSO_ITERS}", fontsize=13, fontweight="bold")
fig.tight_layout()
fig.savefig(CROSS_DIR / "summary_heatmaps_2x2.png", dpi=150)
plt.close(fig)
print(f"  {CROSS_DIR / 'summary_heatmaps_2x2.png'}")

# ═══════════════════════════════════════════════════════════════════════════════
# MASTER RESULTS TABLE
# ═══════════════════════════════════════════════════════════════════════════════
master_txt = CROSS_DIR / "master_results.txt"
with open(master_txt, "w") as f:
    f.write(
        f"Master Results — BER × K Sensitivity\n"
        f"{'='*80}\n"
        f"Config: {ADDR_BITS}-bit addr / {DATA_BITS}-bit data  |  alpha={ALPHA:.2f}  |  "
        f"P={N_PARTICLES}  I={PSO_ITERS}  Seed={SEED}\n"
        f"BER values     : {BER_VALUES}\n"
        f"Snapshot values: {SNAPSHOT_VALUES}\n\n"
    )
    header = (f"{'BER':>6}  {'K':>3}  {'V%':>7}  {'DT%':>7}  {'Comb%':>8}  "
              f"{'Addr%':>7}  {'NMSE':>10}  {'PSNR(dB)':>9}  {'SSIM':>6}  {'Time(s)':>8}\n")
    f.write(header)
    f.write("-" * (len(header) - 1) + "\n")
    for ber in BER_VALUES:
        for n_snap in SNAPSHOT_VALUES:
            r = all_records[ber][n_snap]
            f.write(
                f"{r['ber']:6.3f}  {r['n_snap']:3d}  "
                f"{r['v_pct']:6.1f}%  {r['dt_pct']:6.1f}%  {r['combined_pct']:7.1f}%  "
                f"{r['addr_pct']:6.1f}%  {r['nmse']:10.6f}  "
                f"{r['psnr']:8.2f}  {r['ssim']:6.4f}  {r['elapsed_s']:8.1f}\n"
            )
        f.write("\n")
    f.write(f"\nTotal sweep time: {total_time:.0f} s  ({total_time/60:.1f} min)\n")

print(f"\n[Done] Master table : {master_txt}")
print(f"[Done] All plots    : {CROSS_DIR}")

# ── Console summary ───────────────────────────────────────────────────────────
print(f"\n{'='*80}")
print(f"  FINAL SUMMARY  (alpha={ALPHA:.2f})")
print(f"{'='*80}")
print(f"  {'BER':>6}  {'K':>3}  {'V%':>7}  {'DT%':>7}  {'Comb%':>8}  "
      f"{'Addr%':>7}  {'PSNR(dB)':>9}  {'SSIM':>6}")
print(f"  {'-'*6}  {'-'*3}  {'-'*7}  {'-'*7}  {'-'*8}  {'-'*7}  {'-'*9}  {'-'*6}")
for ber in BER_VALUES:
    for n_snap in SNAPSHOT_VALUES:
        r = all_records[ber][n_snap]
        print(f"  {ber:6.3f}  {n_snap:3d}  "
              f"{r['v_pct']:6.1f}%  {r['dt_pct']:6.1f}%  {r['combined_pct']:7.1f}%  "
              f"{r['addr_pct']:6.1f}%  {r['psnr']:8.2f}  {r['ssim']:6.4f}")
print(f"{'='*80}")
print(f"\n  Total sweep time: {total_time:.0f} s  ({total_time/60:.1f} min)")
