#!/usr/bin/env python3
"""
Combo 4
address = 32-bit
data    = 64-bit
trng_a  = 128-bit (V): represented as 4 x uint32
trng_d  = 256-bit (D): folded to 32-bit for stream, folded to 8-bit for memory
PSO searches 128 + 256 = 384 bits

Outputs:
  results/combo_a32_d64_A128_D256/
    - results.txt          (text summary: keys, mapping stats, Pearson/MSE, image metrics, PSO cost)
    - encoded.txt          (encoded memory dump in hex)
    - comparison.png       (plain / decoded / abs-diff)
    - diff.png             (absolute difference image)
"""

from pathlib import Path
import numpy as np
import pyswarms as ps
import re
import matplotlib.pyplot as plt
from skimage.metrics import peak_signal_noise_ratio as psnr, structural_similarity as ssim
import time
start_time = time.time()
# ---------------- user-tunable settings ----------------
SEED = 42
ADDR_SAMPLE_BITS = 6      # <- you can change this manually
N_PARTICLES = 7000        # <- you can change this manually
PSO_ITERS   = 7500        # <- total max iterations, you can change
PSO_OPTIONS = {'c1':1.5, 'c2':1.5, 'w':0.7}  # <- you can change this manually
USE_STREAM_FOR_PSO = True # True: stream fitness; False: memory-byte MSE fitness

# ---- Version-agnostic early stopping (manual chunking) ----
EARLY_IMPROVE_THR = 1e-6   # consider "no improvement" if best_cost improves < this
EARLY_PATIENCE    = 3      # stop after this many consecutive no-improvement chunks
CHUNK_ITERS       = 300    # run optimizer in chunks; adjust as desired

# ---------------- fixed image/memory settings ----------------
MEM_SIZE   = 8192
IMAGE_SIZE = 8192
WIDTH      = 128
PLAIN_FILE = "dog_image_mem.txt"

# ---------------- combo constants ----------------
ADDR_BITS   = 32
DATA_BITS   = 64
TRNGA_BITS  = 128
TRNGD_BITS  = 256
COMBO_NAME  = f"combo_a{ADDR_BITS}_d{DATA_BITS}_A{TRNGA_BITS}_D{TRNGD_BITS}"
OUT_DIR     = Path("results") / COMBO_NAME
OUT_DIR.mkdir(parents=True, exist_ok=True)
RESULTS_TXT = OUT_DIR / "results.txt"

# ---------------- RNG & table ----------------
rng = np.random.default_rng(SEED)
T_TRUE = rng.integers(0, 1 << 32, size=16, dtype=np.uint32)  # 16-entry table (32-bit)

# ---------------- helpers ----------------
def load_hex_bytes(path: str, expected_size: int | None = None) -> np.ndarray:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"{path} not found.")
    hex_chars = set("0123456789abcdefABCDEF")
    out = []
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line:
            continue
        if '//' in line:
            line = line.split('//', 1)[0].strip()
            if not line:
                continue
        tokens = re.split(r'[,\s]+', line)
        for tok in tokens:
            if not tok:
                continue
            tok2 = tok[2:] if tok.startswith(("0x","0X")) else tok
            if all(c in hex_chars for c in tok2):
                if len(tok2) % 2 == 0 and len(tok2) >= 2:
                    for i in range(0, len(tok2), 2):
                        try:
                            out.append(int(tok2[i:i+2], 16) & 0xFF)
                        except ValueError:
                            pass
                    continue
                if len(tok2) == 1:
                    try:
                        out.append(int(tok2, 16) & 0xFF)
                        continue
                    except ValueError:
                        pass
                try:
                    out.append(int(tok2, 16) & 0xFF)
                    continue
                except ValueError:
                    continue
            else:
                try:
                    out.append(int(tok, 16) & 0xFF)
                except Exception:
                    continue
    if expected_size is not None:
        if len(out) < expected_size:
            out.extend([0] * (expected_size - len(out)))
        elif len(out) > expected_size:
            out = out[:expected_size]
    return np.array(out, dtype=np.uint8)

def fold_u32_array_to_u32(u32arr: np.ndarray) -> np.uint32:
    acc = np.uint32(0)
    for x in u32arr:
        acc ^= np.uint32(int(x))
    return acc

def fold_bytes_to_mask8(byte_arr: np.ndarray) -> np.uint8:
    acc = 0
    for b in byte_arr:
        acc ^= int(b)
    return np.uint8(acc & 0xFF)

def scramble_addrs(addrs: np.ndarray, v_parts: np.ndarray) -> np.ndarray:
    """addr width = 32 bits; V parts are uint32; XOR all parts with addr."""
    a = addrs.astype(np.uint32)
    s = a ^ v_parts[0].astype(np.uint32)
    s ^= v_parts[1].astype(np.uint32)
    s ^= v_parts[2].astype(np.uint32)
    s ^= v_parts[3].astype(np.uint32)
    return s.astype(np.uint32)

def stream_table(addrs, v_parts, d32_folded) -> np.ndarray:
    s = scramble_addrs(addrs, v_parts)
    idx = (s & np.uint32(0xF)).astype(np.intp)  # low-nibble index
    return T_TRUE[idx] ^ np.uint32(d32_folded)

def encode_store_image_to_memory(plain: np.ndarray, v_parts: np.ndarray, d32_folded: np.uint32) -> np.ndarray:
    addrs = np.arange(len(plain), dtype=np.uint32)
    mapped = scramble_addrs(addrs, v_parts)
    mem = np.zeros(MEM_SIZE, dtype=np.uint8)
    dd = int(d32_folded)
    mask8 = np.uint8(((dd >> 0) & 0xFF) ^ ((dd >> 8) & 0xFF) ^ ((dd >> 16) & 0xFF) ^ ((dd >> 24) & 0xFF))
    mem_idx = (mapped % np.uint32(MEM_SIZE)).astype(np.intp)
    mem[mem_idx] = (plain ^ mask8).astype(np.uint8)
    return mem

def retrieve_image_from_memory(mem: np.ndarray, v_parts: np.ndarray, d32_folded: np.uint32, L=IMAGE_SIZE) -> np.ndarray:
    addrs = np.arange(L, dtype=np.uint32)
    mapped = scramble_addrs(addrs, v_parts)
    dd = int(d32_folded)
    mask8 = np.uint8(((dd >> 0) & 0xFF) ^ ((dd >> 8) & 0xFF) ^ ((dd >> 16) & 0xFF) ^ ((dd >> 24) & 0xFF))
    mem_idx = (mapped % np.uint32(MEM_SIZE)).astype(np.intp)
    return (mem[mem_idx] ^ mask8).astype(np.uint8)

def normalized_mse(a, b):
    diff = (a.astype(np.int16) - b.astype(np.int16)).astype(np.float64)
    return (diff * diff).mean() / (255.0 ** 2)

# ---------------- generate true keys for this combo ----------------
# V: 128 bits as 4 x uint32
V_TRUE_PARTS = rng.integers(0, 1 << 32, size=TRNGA_BITS // 32, dtype=np.uint32)

# D: 256 bits -> bytes -> fold to 32-bit (stream)
D_TRUE_BYTES = rng.integers(0, 256, size=TRNGD_BITS // 8, dtype=np.uint8)
if len(D_TRUE_BYTES) % 4 != 0:
    D_TRUE_BYTES = np.pad(D_TRUE_BYTES, (4 - (len(D_TRUE_BYTES) % 4), 0), constant_values=0)
D_TRUE_FOLD32 = fold_u32_array_to_u32(D_TRUE_BYTES.view(np.uint32).astype(np.uint32))

# ---------------- load plaintext & encode memory with TRUE keys ----------------
plain = load_hex_bytes(PLAIN_FILE, IMAGE_SIZE)
mem_encoded = encode_store_image_to_memory(plain, V_TRUE_PARTS, D_TRUE_FOLD32)
Path(OUT_DIR / "encoded.txt").write_text("\n".join(f"{b:02X}" for b in mem_encoded))

# ---------------- prepare PSO samples ----------------
ADDR_UPPER = 1 << ADDR_SAMPLE_BITS
test_addrs = rng.integers(0, ADDR_UPPER, size=50_000, dtype=np.uint32)

if USE_STREAM_FOR_PSO:
    gold = stream_table(test_addrs, V_TRUE_PARTS, D_TRUE_FOLD32)
else:
    mapped = scramble_addrs(test_addrs, V_TRUE_PARTS)
    mem_idx = (mapped % np.uint32(MEM_SIZE)).astype(np.intp)
    gold = (mem_encoded[mem_idx] ^ fold_bytes_to_mask8(D_TRUE_BYTES)).astype(np.uint8)

# ---------------- PSO mapping ----------------
DIM = TRNGA_BITS + TRNGD_BITS  # 128 + 256 = 384

def bits_to_keys(bits: np.ndarray):
    b = np.round(bits).astype(np.uint8)

    # V parts (4 x uint32)
    v_bits = b[:TRNGA_BITS]
    v_bytes = np.packbits(v_bits, bitorder='little')[::-1].copy()
    if len(v_bytes) % 4 != 0:
        v_bytes = np.pad(v_bytes, (4 - (len(v_bytes) % 4), 0), constant_values=0)
    v_parts = v_bytes.view(np.uint32).astype(np.uint32)

    # D bytes & fold32
    d_bits = b[TRNGA_BITS:]
    d_bytes = np.packbits(d_bits, bitorder='little')[::-1].copy()
    if len(d_bytes) % 4 != 0:
        d_bytes = np.pad(d_bytes, (4 - (len(d_bytes) % 4), 0), constant_values=0)
    d_u32 = d_bytes.view(np.uint32).astype(np.uint32)
    d_fold32 = fold_u32_array_to_u32(d_u32)

    return v_parts, d_fold32, d_bytes

# NOTE: accept **kwargs so older PySwarms (that forwards kwargs) won't crash
def fitness(particles: np.ndarray, **kwargs) -> np.ndarray:
    n = particles.shape[0]
    scores = np.empty(n, dtype=np.float64)
    gold_f = gold.astype(np.float64)

    for i in range(n):
        v_parts_i, d_fold32_i, d_bytes_i = bits_to_keys(particles[i])

        if USE_STREAM_FOR_PSO:
            cand = stream_table(test_addrs, v_parts_i, d_fold32_i).astype(np.float64)
            r = np.corrcoef(gold_f, cand)[0, 1]
            if np.isnan(r): r = 0.0
            # small Hamming-like bonus
            ham = 0
            for k in range(len(V_TRUE_PARTS)):
                ham += int((int(v_parts_i[k]) ^ int(V_TRUE_PARTS[k])).bit_count())
            # D: exact bit diff via bytes
            L = max(len(d_bytes_i), len(D_TRUE_BYTES))
            di = np.pad(d_bytes_i, (L - len(d_bytes_i), 0), constant_values=0)
            dt = np.pad(D_TRUE_BYTES, (L - len(D_TRUE_BYTES), 0), constant_values=0)
            for a, b in zip(di, dt):
                ham += int(bin(int(a ^ b)).count("1"))
            scores[i] = (1.0 - r) + 1e-4 * ham
        else:
            mapped = scramble_addrs(test_addrs, v_parts_i)
            mem_idx = (mapped % np.uint32(MEM_SIZE)).astype(np.intp)
            mask8 = fold_bytes_to_mask8(d_bytes_i)
            cand = (mem_encoded[mem_idx] ^ mask8).astype(np.uint8)
            diff = (cand.astype(np.int16) - gold.astype(np.int16)).astype(np.float64)
            mse = (diff * diff).mean() / (255.0 ** 2)
            ham = 0
            for k in range(len(V_TRUE_PARTS)):
                ham += int((int(v_parts_i[k]) ^ int(V_TRUE_PARTS[k])).bit_count())
            L = max(len(d_bytes_i), len(D_TRUE_BYTES))
            di = np.pad(d_bytes_i, (L - len(d_bytes_i), 0), constant_values=0)
            dt = np.pad(D_TRUE_BYTES, (L - len(D_TRUE_BYTES), 0), constant_values=0)
            for a, b in zip(di, dt):
                ham += int(bin(int(a ^ b)).count("1"))
            scores[i] = mse + 1e-4 * ham
    return scores

bounds = (np.zeros(DIM), np.ones(DIM))
optimizer = ps.single.GlobalBestPSO(n_particles=N_PARTICLES, dimensions=DIM, options=PSO_OPTIONS, bounds=bounds)

print(f"Running PSO (manual early stopping): {COMBO_NAME}, dim={DIM}")
remaining = PSO_ITERS
best_cost_overall = np.inf
best_bits_overall = None
patience_left = EARLY_PATIENCE

while remaining > 0:
    this_chunk = min(CHUNK_ITERS, remaining)
    cost, best = optimizer.optimize(fitness, iters=this_chunk, verbose=True)
    remaining -= this_chunk

    # improvement check
    if best_cost_overall - cost > EARLY_IMPROVE_THR:
        best_cost_overall = cost
        best_bits_overall = best.copy()
        patience_left = EARLY_PATIENCE
    else:
        patience_left -= 1
        if patience_left <= 0:
            print(f"[Early stop] No improvement > {EARLY_IMPROVE_THR} for {EARLY_PATIENCE} chunks.")
            break

if best_bits_overall is None:
    best_bits_overall = best
final_cost = best_cost_overall if np.isfinite(best_cost_overall) else cost

best_bits = np.round(best_bits_overall).astype(np.uint8)
V_REC, D_REC_FOLD32, D_REC_BYTES = bits_to_keys(best_bits)

# ---------------- final checks, mapping & images ----------------
# Pearson or MSE on the PSO test set
if USE_STREAM_FOR_PSO:
    cand_best = stream_table(test_addrs, V_REC, D_REC_FOLD32).astype(np.float64)
    r_final = float(np.corrcoef(gold.astype(np.float64), cand_best)[0, 1])
else:
    mapped_full = scramble_addrs(np.arange(IMAGE_SIZE, dtype=np.uint32), V_REC)
    mem_idx_full = (mapped_full % np.uint32(MEM_SIZE)).astype(np.intp)
    dec_full = (mem_encoded[mem_idx_full] ^ fold_bytes_to_mask8(D_REC_BYTES)).astype(np.uint8)
    r_final = 1.0 - (((dec_full.astype(int) - plain.astype(int)) ** 2).mean() / (255.0 ** 2))

# Mapping similarity over first 65536 logical addresses
addrs32 = np.arange(1 << 16, dtype=np.uint32)
s_true = scramble_addrs(addrs32, V_TRUE_PARTS)
s_rec  = scramble_addrs(addrs32, V_REC)
idx_true = (s_true & np.uint32(0xF)).astype(np.uint8)
idx_rec  = (s_rec  & np.uint32(0xF)).astype(np.uint8)
addr_matches = int((s_true == s_rec).sum())
idx_matches  = int((idx_true == idx_rec).sum())

# Bit diffs
v_bitdiff = sum(int((int(V_TRUE_PARTS[k]) ^ int(V_REC[k])).bit_count()) for k in range(len(V_TRUE_PARTS)))
d_bitdiff = 0
L = max(len(D_TRUE_BYTES), len(D_REC_BYTES))
dt = np.pad(D_TRUE_BYTES, (L - len(D_TRUE_BYTES), 0), constant_values=0)
dr = np.pad(D_REC_BYTES,  (L - len(D_REC_BYTES),  0), constant_values=0)
for a, b in zip(dt, dr):
    d_bitdiff += int(bin(int(a ^ b)).count("1"))

# Decode entire image using recovered keys
decoded = retrieve_image_from_memory(mem_encoded, V_REC, D_REC_FOLD32, L=IMAGE_SIZE)

nmse_val = normalized_mse(decoded, plain)
try:
    psnr_val = psnr(plain, decoded, data_range=255)
except Exception:
    psnr_val = float('nan')
try:
    ssim_val = ssim(plain, decoded, data_range=255)
except Exception:
    ssim_val = float('nan')
exact_matches = int((decoded == plain).sum())

# ---------------- write textual results ----------------
with open(RESULTS_TXT, 'w') as rf:
    rf.write(f"Combo: {COMBO_NAME}\n")
    rf.write(f"ADDR_SAMPLE_BITS={ADDR_SAMPLE_BITS}, USE_STREAM_FOR_PSO={USE_STREAM_FOR_PSO}\n")
    rf.write(f"PSO: particles={N_PARTICLES}, iters={PSO_ITERS}, options={PSO_OPTIONS}\n")
    rf.write(f"Manual Early Stopping: improve_thr={EARLY_IMPROVE_THR}, patience_chunks={EARLY_PATIENCE}, chunk_iters={CHUNK_ITERS}\n")
    rf.write(f"True V parts: {[int(x) for x in V_TRUE_PARTS]}\n")
    rf.write(f"Rec  V parts: {[int(x) for x in V_REC]}\n")
    rf.write(f"V bit differences: {v_bitdiff} / {TRNGA_BITS}\n")
    rf.write(f"D bit differences (exact by bytes): {d_bitdiff} / {TRNGD_BITS}\n")
    rf.write(f"Addr exact matches over 0..65535: {addr_matches}/{1<<16}\n")
    rf.write(f"Index(low4) matches over 0..65535: {idx_matches}/{1<<16}\n")
    if USE_STREAM_FOR_PSO:
        rf.write(f"Final Pearson (gold vs recovered stream on test set): {r_final}\n")
    else:
        rf.write(f"Final 1-MSE (decoded vs plain) on test sample: {r_final}\n")
    rf.write(f"Image NMSE: {nmse_val}\nPSNR: {psnr_val}\nSSIM: {ssim_val}\n")
    rf.write(f"Exact byte matches in decoded: {exact_matches} / {IMAGE_SIZE}\n")
    rf.write(f"PSO best cost: {final_cost}\n")
end_time = time.time()
total_time = end_time - start_time
with open(RESULTS_TXT, "a") as rf:
    rf.write(f"Total runtime (seconds): {total_time:.3f}\n")
# ---------------- save images ----------------
height = IMAGE_SIZE // WIDTH
plain_img = plain[:height * WIDTH].reshape((height, WIDTH))
dec_img   = decoded[:height * WIDTH].reshape((height, WIDTH))
diff_img  = np.abs(dec_img.astype(int) - plain_img.astype(int)).astype(np.uint8)

plt.imsave(OUT_DIR / "diff.png", diff_img, cmap='gray', vmin=0, vmax=255)

fig, ax = plt.subplots(1, 3, figsize=(14, 6))
ax[0].imshow(plain_img, cmap='gray', vmin=0, vmax=255); ax[0].set_title('Plain'); ax[0].axis('off')
ax[1].imshow(dec_img,   cmap='gray', vmin=0, vmax=255); ax[1].set_title('Decoded (recovered)'); ax[1].axis('off')
ax[2].imshow(diff_img,  cmap='gray', vmin=0, vmax=255); ax[2].set_title('Abs diff'); ax[2].axis('off')
plt.tight_layout(); plt.savefig(OUT_DIR / "comparison.png"); plt.close(fig)

print(f"Saved results to {OUT_DIR}")

