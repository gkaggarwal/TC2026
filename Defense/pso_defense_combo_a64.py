#!/usr/bin/env python3
"""
pso_defence_combo_param.py

Parameterized PSO harness that runs the FIX-A (stage-start XOR) mapping
attack on multiple (address_width, data_width) combinations.

This variant:
 - runs pyswarms.optimize in small chunks with verbose=False to avoid multiple tqdm bars
 - prints a single-line progress update for each combo
 - records PSO elapsed time per combo in results.json / results.txt
 - otherwise keeps the mapping, folding semantics and outputs unchanged
"""

from pathlib import Path
import numpy as np
import pyswarms as ps
import re
import matplotlib.pyplot as plt
from skimage.metrics import peak_signal_noise_ratio as psnr, structural_similarity as ssim
import shutil
import json
import time
import sys

# ---------------- portable helpers ----------------
def popcount(x: int) -> int:
    try:
        return int(x).bit_count()
    except Exception:
        # fallback for older Pythons
        return bin(int(x) & 0xFFFFFFFFFFFFFFFF).count("1")

def load_hex_bytes(path: str, expected_size: int = None) -> np.ndarray:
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
            line = line.split('//',1)[0].strip()
            if not line: continue
        toks = re.split(r'[, \t]+', line)
        for tok in toks:
            if not tok: continue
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
                        out.append(int(tok2, 16) & 0xFF); continue
                    except ValueError:
                        pass
                try:
                    out.append(int(tok2, 16) & 0xFF); continue
                except ValueError:
                    pass
            else:
                try:
                    out.append(int(tok, 16) & 0xFF)
                except Exception:
                    pass
    if expected_size is not None:
        if len(out) < expected_size:
            out.extend([0] * (expected_size - len(out)))
        elif len(out) > expected_size:
            out = out[:expected_size]
    return np.array(out, dtype=np.uint8)

def fold_bytes_to_u32(byte_arr: np.ndarray) -> np.uint32:
    ba = np.array(byte_arr, dtype=np.uint8)
    if len(ba) % 4 != 0:
        pad = 4 - (len(ba) % 4)
        ba = np.pad(ba, (pad,0), constant_values=0)
    u32 = ba.view(np.uint32)[0:len(ba)//4]
    acc = np.uint32(0)
    for x in u32:
        acc ^= np.uint32(int(x))
    return acc

def fold_u32_to_mask8(d32: np.uint32) -> np.uint8:
    x = int(d32)
    return np.uint8(((x>>0)&0xFF) ^ ((x>>8)&0xFF) ^ ((x>>16)&0xFF) ^ ((x>>24)&0xFF))

# ---------------- FIX-A scrambler factory ----------------
def make_scrambler_for(mem_size: int, low_bits: int = 2):
    assert (mem_size & (mem_size - 1)) == 0, "mem_size must be power of two"
    K = int(np.log2(mem_size))
    HIGH_K = K - low_bits
    HIGH_MASK = (1 << HIGH_K) - 1

    def scramble_addrs_stageblock(addrs: np.ndarray, v_parts: np.ndarray):
        a = addrs.astype(np.uint64)
        group = (a & np.uint64((1 << low_bits) - 1)).astype(np.uint64)
        a_high = (a >> np.uint64(low_bits)).astype(np.uint64) & np.uint64(HIGH_MASK)

        v0 = np.uint64(int(v_parts[0]) & HIGH_MASK)
        v1 = np.uint64(int(v_parts[1]) & HIGH_MASK)
        v2 = np.uint64(int(v_parts[2]) & HIGH_MASK)
        v3 = np.uint64(int(v_parts[3]) & HIGH_MASK)

        s0 = a_high ^ v0
        s0 = s0 ^ v1
        s0 = s0 ^ v2
        s0 = s0 ^ v3

        s1 = a_high ^ v1
        s1 = s1 ^ v2
        s1 = s1 ^ v3

        s2 = a_high ^ v2
        s2 = s2 ^ v3

        s3 = a_high ^ v3

        res_high = np.empty_like(a_high)
        m0 = (group == 0)
        m1 = (group == 1)
        m2 = (group == 2)
        m3 = (group == 3)
        if m0.any(): res_high[m0] = s0[m0]
        if m1.any(): res_high[m1] = s1[m1]
        if m2.any(): res_high[m2] = s2[m2]
        if m3.any(): res_high[m3] = s3[m3]

        res_high = res_high & np.uint64(HIGH_MASK)
        mem_idx = (group << np.uint64(HIGH_K)) | res_high
        return mem_idx.astype(np.uint64)

    return scramble_addrs_stageblock

# ---------------- main parameterized experiment ----------------
if __name__ == "__main__":
    # ---------- user settings ----------
    SEED = 42
    rng = np.random.default_rng(SEED)

    # COMBOS: change this list to run different address/data widths
    COMBOS = [
        (64, 8),
        (64, 16),
        (64, 32),
        (64, 64),
    ]

    # PSO / experiment settings
    N_PARTICLES = 6000
    PSO_ITERS = 6500
    PSO_OPTIONS = {'c1':1.5,'c2':1.5,'w':0.7}
    ADDR_SAMPLE_BITS = 3    # attacker probe range
    USE_STREAM_FOR_PSO = True
    STREAM_MODE = "low"     # low/mid/high
    N_TEST = 50000
    MEM_SIZE_BASE = 8192    # fixed memory size across combos (same as your earlier harness)
    IMAGE_SIZE_BASE = 8192
    PLAIN_FILE = "dog_image_mem.txt"

    # chunked PSO settings to avoid multiple progress bars
    CHUNK_ITERS = 10   # number of iterations per pyswarms.optimize call (change to tune update frequency)

    OUT_ROOT = Path("results")
    OUT_ROOT.mkdir(exist_ok=True)

    # quick safety check
    if not Path(PLAIN_FILE).exists():
        raise FileNotFoundError(f"Plaintext file {PLAIN_FILE} not found in cwd.")

    for combo in COMBOS:
        if isinstance(combo, tuple):
            ADDR_WIDTH, DATA_WIDTH = combo
            TRNGA_BITS = 4 * ADDR_WIDTH
            TRNGD_BITS = max(32, 4 * DATA_WIDTH)
        elif isinstance(combo, dict):
            ADDR_WIDTH = combo.get("addr_width")
            DATA_WIDTH = combo.get("data_width")
            TRNGA_BITS = combo.get("trnga_bits", 4 * ADDR_WIDTH)
            TRNGD_BITS = combo.get("trngd_bits", max(32, 4 * DATA_WIDTH))
        else:
            raise ValueError("COMBOS entries must be tuple or dict")

        MEM_SIZE = MEM_SIZE_BASE
        IMAGE_SIZE = IMAGE_SIZE_BASE
        K = int(np.log2(MEM_SIZE))
        assert ADDR_WIDTH <= 64 and DATA_WIDTH <= 64

        combo_name = f"combo_a{ADDR_WIDTH}_d{DATA_WIDTH}_A{TRNGA_BITS}_D{TRNGD_BITS}"
        out_dir = OUT_ROOT / combo_name
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        rng = np.random.default_rng(SEED)  # deterministic per combo for reproducibility

        # table and secrets
        T_TRUE = rng.integers(0, 1 << 32, size=16, dtype=np.uint32)

        PARTS = 4
        if TRNGA_BITS % PARTS != 0:
            raise ValueError("TRNGA_BITS must be divisible by 4")
        PART_WIDTH = TRNGA_BITS // PARTS
        if PART_WIDTH == 8:
            v_dtype = np.uint8
        elif PART_WIDTH == 16:
            v_dtype = np.uint16
        elif PART_WIDTH == 32:
            v_dtype = np.uint32
        else:
            v_dtype = np.uint64

        V_TRUE_PARTS = rng.integers(0, 1 << PART_WIDTH, size=PARTS, dtype=v_dtype)

        n_d_bytes = (TRNGD_BITS + 7) // 8
        D_TRUE_BYTES = rng.integers(0, 256, size=n_d_bytes, dtype=np.uint8)
        D_TRUE_FOLD32 = fold_bytes_to_u32(D_TRUE_BYTES)
        D_TRUE_MASK8 = fold_u32_to_mask8(D_TRUE_FOLD32)

        scramble = make_scrambler_for(MEM_SIZE, low_bits=2)

        def scramble_addrs_for(addrs, v_parts):
            return scramble(addrs, v_parts)

        def stream_table(addrs, v_parts, d32, mode=STREAM_MODE):
            s = scramble_addrs_for(addrs, v_parts)
            if mode == "high":
                idx = (s >> np.uint64(12)) & np.uint64(0xF)
            elif mode == "mid":
                idx = (s >> np.uint64(8)) & np.uint64(0xF)
            else:
                idx = s & np.uint64(0xF)
            return (T_TRUE[idx.astype(np.intp)] ^ d32).astype(np.uint32)

        def encode_store_image(plain_bytes: np.ndarray, v_parts, d32_fold32):
            addrs = np.arange(len(plain_bytes), dtype=np.uint64)
            mapped = scramble_addrs_for(addrs, v_parts)
            mem = np.zeros(MEM_SIZE, dtype=np.uint8)
            mask8 = fold_u32_to_mask8(d32_fold32)
            mem_idx = (mapped % np.uint64(MEM_SIZE)).astype(np.intp)
            mem[mem_idx] = (plain_bytes ^ mask8).astype(np.uint8)
            return mem

        def retrieve_image(mem, v_parts, d32_fold32, L=IMAGE_SIZE):
            addrs = np.arange(L, dtype=np.uint64)
            mapped = scramble_addrs_for(addrs, v_parts)
            mask8 = fold_u32_to_mask8(d32_fold32)
            mem_idx = (mapped % np.uint64(MEM_SIZE)).astype(np.intp)
            return (mem[mem_idx] ^ mask8).astype(np.uint8)

        # prepare plaintext & encoded memory
        plain = load_hex_bytes(PLAIN_FILE, expected_size=IMAGE_SIZE)
        mem_encoded = encode_store_image(plain, V_TRUE_PARTS, D_TRUE_FOLD32)
        Path(out_dir / "encoded.txt").write_text("\n".join(f"{b:02X}" for b in mem_encoded))

        # PSO test addresses & gold
        ADDR_UPPER = 1 << ADDR_SAMPLE_BITS
        test_addrs = rng.integers(0, ADDR_UPPER, size=N_TEST, dtype=np.uint64)

        if USE_STREAM_FOR_PSO:
            gold = stream_table(test_addrs, V_TRUE_PARTS, D_TRUE_FOLD32)
        else:
            mapped = scramble_addrs_for(test_addrs, V_TRUE_PARTS)
            mem_idx = (mapped % np.uint64(MEM_SIZE)).astype(np.intp)
            gold = (mem_encoded[mem_idx] ^ fold_u32_to_mask8(D_TRUE_FOLD32)).astype(np.uint8)

        # PSO bit packing & unpacking
        DIM = TRNGA_BITS + TRNGD_BITS

        def bits_to_keys(bits_arr: np.ndarray):
            b = np.round(bits_arr).astype(np.uint8)
            v_bits = b[:TRNGA_BITS]
            d_bits = b[TRNGA_BITS:TRNGA_BITS+TRNGD_BITS]

            v_bytes = np.packbits(v_bits, bitorder='little')[::-1].copy()
            vb_len = (TRNGA_BITS + 7) // 8
            if len(v_bytes) < vb_len:
                v_bytes = np.pad(v_bytes, (vb_len - len(v_bytes), 0), constant_values=0)
            v_bytes = v_bytes[:vb_len]

            part_bytes = vb_len // PARTS
            v_parts_list = []
            for p in range(PARTS):
                chunk = v_bytes[p*part_bytes:(p+1)*part_bytes]
                val = int.from_bytes(chunk.tobytes(), byteorder='big')
                v_parts_list.append(val)
            v_parts_arr = np.array(v_parts_list, dtype=np.uint64)

            d_bytes = np.packbits(d_bits, bitorder='little')[::-1].copy()
            db_len = (TRNGD_BITS + 7) // 8
            if len(d_bytes) < db_len:
                d_bytes = np.pad(d_bytes, (db_len - len(d_bytes), 0), constant_values=0)
            d_bytes = d_bytes[:db_len]
            d_fold32 = fold_bytes_to_u32(d_bytes)
            return v_parts_arr, d_fold32, d_bytes

        # fitness
        def fitness(particles: np.ndarray, **kwargs) -> np.ndarray:
            n = particles.shape[0]
            scores = np.empty(n, dtype=np.float64)
            gold_f = gold.astype(np.float64)
            for i in range(n):
                v_parts_i, d_fold32_i, d_bytes_i = bits_to_keys(particles[i])
                if USE_STREAM_FOR_PSO:
                    cand = stream_table(test_addrs, v_parts_i, d_fold32_i).astype(np.float64)
                    r = np.corrcoef(gold_f, cand)[0,1]
                    if np.isnan(r): r = 0.0
                    ham = 0
                    for k in range(PARTS):
                        ham += popcount(int(v_parts_i[k]) ^ int(V_TRUE_PARTS[k]))
                    Ld = max(len(d_bytes_i), len(D_TRUE_BYTES))
                    di = np.pad(d_bytes_i, (Ld - len(d_bytes_i), 0), constant_values=0)
                    dt = np.pad(D_TRUE_BYTES, (Ld - len(D_TRUE_BYTES), 0), constant_values=0)
                    for a,b in zip(di, dt):
                        ham += popcount(int(a) ^ int(b))
                    scores[i] = (1.0 - r) + 1e-4 * ham
                else:
                    mapped = scramble_addrs_for(test_addrs, v_parts_i)
                    mem_idx = (mapped % np.uint64(MEM_SIZE)).astype(np.intp)
                    mask8 = fold_u32_to_mask8(d_fold32_i)
                    cand = (mem_encoded[mem_idx] ^ mask8).astype(np.uint8)
                    diff = (cand.astype(np.int16) - gold.astype(np.int16)).astype(np.float64)
                    mse = (diff*diff).mean() / (255.0**2)
                    ham = 0
                    for k in range(PARTS):
                        ham += popcount(int(v_parts_i[k]) ^ int(V_TRUE_PARTS[k]))
                    Ld = max(len(d_bytes_i), len(D_TRUE_BYTES))
                    di = np.pad(d_bytes_i, (Ld - len(d_bytes_i), 0), constant_values=0)
                    dt = np.pad(D_TRUE_BYTES, (Ld - len(D_TRUE_BYTES), 0), constant_values=0)
                    for a,b in zip(di, dt):
                        ham += popcount(int(a) ^ int(b))
                    scores[i] = mse + 1e-4 * ham
            return scores

        # ---------------- run PSO (chunked, single-line progress + timing) ----------------
        print(f"\n=== Running combo: {combo_name} ===")
        print(f"ADDR_WIDTH={ADDR_WIDTH}, DATA_WIDTH={DATA_WIDTH}, TRNGA_BITS={TRNGA_BITS}, TRNGD_BITS={TRNGD_BITS}")
        print(f"MEM_SIZE={MEM_SIZE}, IMAGE_SIZE={IMAGE_SIZE}, PSO dim={DIM}")

        bounds = (np.zeros(DIM), np.ones(DIM))
        optimizer = ps.single.GlobalBestPSO(n_particles=N_PARTICLES, dimensions=DIM,
                                            options=PSO_OPTIONS, bounds=bounds)

        chunk = CHUNK_ITERS if CHUNK_ITERS > 0 else PSO_ITERS
        start_t = time.time()
        done_iters = 0
        best = None
        cost = None

        # call optimize in chunks with verbose=False to avoid multiple bars
        while done_iters < PSO_ITERS:
            iters_now = min(chunk, PSO_ITERS - done_iters)
            c, b = optimizer.optimize(fitness, iters=iters_now, verbose=False)
            cost, best = c, b
            done_iters += iters_now
            pct = 100.0 * done_iters / PSO_ITERS
            print(f"\rPSO progress: {done_iters}/{PSO_ITERS} iterations ({pct:5.1f}%) - best_cost={cost:.6g}", end='', flush=True)

        elapsed = time.time() - start_t
        print()  # newline after progress line
        print(f"PSO finished in {elapsed:.2f}s, best cost {cost:.6g}")

        # ---------------- unpack best & evaluate ----------------
        best_bits = np.round(best).astype(np.uint8)
        V_REC_parts, D_REC_fold32, D_REC_bytes = bits_to_keys(best_bits)

        if USE_STREAM_FOR_PSO:
            cand_best = stream_table(test_addrs, V_REC_parts, D_REC_fold32).astype(np.float64)
            r_final = float(np.corrcoef(gold.astype(np.float64), cand_best)[0,1])
        else:
            mapped_full = scramble_addrs_for(np.arange(IMAGE_SIZE, dtype=np.uint64), V_REC_parts)
            mem_idx_full = (mapped_full % np.uint64(MEM_SIZE)).astype(np.intp)
            dec_full = (mem_encoded[mem_idx_full] ^ fold_u32_to_mask8(D_REC_fold32)).astype(np.uint8)
            r_final = 1.0 - (((dec_full.astype(int) - plain.astype(int)) ** 2).mean() / (255.0 ** 2))

        addrs_sample = np.arange(min(1<<16, IMAGE_SIZE), dtype=np.uint64)
        s_true = scramble_addrs_for(addrs_sample, V_TRUE_PARTS)
        s_rec  = scramble_addrs_for(addrs_sample, V_REC_parts)
        addr_matches = int((s_true == s_rec).sum())
        idx_true = (s_true & np.uint64(0xF)).astype(np.uint8)
        idx_rec  = (s_rec & np.uint64(0xF)).astype(np.uint8)
        idx_matches = int((idx_true == idx_rec).sum())

        v_bitdiff = sum(popcount(int(V_TRUE_PARTS[k]) ^ int(V_REC_parts[k])) for k in range(PARTS))
        d_bitdiff = 0
        Ld = max(len(D_TRUE_BYTES), len(D_REC_bytes))
        dt = np.pad(D_TRUE_BYTES, (Ld - len(D_TRUE_BYTES), 0), constant_values=0)
        dr = np.pad(D_REC_bytes, (Ld - len(D_REC_bytes), 0), constant_values=0)
        for a,b in zip(dt, dr):
            d_bitdiff += popcount(int(a) ^ int(b))

        decoded = retrieve_image(mem_encoded, V_REC_parts, D_REC_fold32, L=IMAGE_SIZE)
        def normalized_mse(a,b):
            diff = (a.astype(np.int16) - b.astype(np.int16)).astype(np.float64)
            return (diff*diff).mean() / (255.0**2)
        nmse_val = normalized_mse(decoded, plain)
        try: psnr_val = psnr(plain, decoded, data_range=255)
        except: psnr_val = float('nan')
        try: ssim_val = ssim(plain, decoded, data_range=255)
        except: ssim_val = float('nan')
        exact_matches = int((decoded == plain).sum())

        # ---------------- save textual results ----------------
        results = {
            "combo": combo_name,
            "addr_width": ADDR_WIDTH,
            "data_width": DATA_WIDTH,
            "TRNGA_BITS": TRNGA_BITS,
            "TRNGD_BITS": TRNGD_BITS,
            "V_true_parts": [int(x) for x in V_TRUE_PARTS.tolist()],
            "V_rec_parts": [int(x) for x in V_REC_parts.tolist()],
            "v_bitdiff": int(v_bitdiff),
            "d_bitdiff": int(d_bitdiff),
            "addr_matches_sample": int(addr_matches),
            "idx_matches_sample": int(idx_matches),
            "r_final": float(r_final),
            "nmse": float(nmse_val),
            "psnr": float(psnr_val),
            "ssim": float(ssim_val),
            "exact_matches": int(exact_matches),
            "pso_cost": float(cost),
            "pso_time_s": float(elapsed),
            "psoparams": {"particles": N_PARTICLES, "iters": PSO_ITERS, "options": PSO_OPTIONS}
        }
        with open(out_dir / "results.txt","w") as f:
            json.dump(results, f, indent=2)

        # ---------------- save images ----------------
        height = IMAGE_SIZE // 128 if IMAGE_SIZE >= 128 else int(np.sqrt(IMAGE_SIZE))
        if height < 1: height = 1
        width = IMAGE_SIZE // height
        plain_img = plain[:height*width].reshape((height, width))
        dec_true = retrieve_image(mem_encoded, V_TRUE_PARTS, D_TRUE_FOLD32, L=IMAGE_SIZE)
        dec_rec = decoded
        dec_true_img = dec_true[:height*width].reshape((height,width))
        dec_rec_img = dec_rec[:height*width].reshape((height,width))
        diff_img = np.abs(dec_true.astype(int) - dec_rec.astype(int)).astype(np.uint8)[:height*width].reshape((height,width))

        fig, ax = plt.subplots(1,4, figsize=(16,4))
        ax[0].imshow(plain_img, cmap='gray', vmin=0, vmax=255); ax[0].set_title('Plain'); ax[0].axis('off')
        ax[1].imshow(dec_true_img, cmap='gray', vmin=0, vmax=255); ax[1].set_title('Decoded (true)'); ax[1].axis('off')
        ax[2].imshow(dec_rec_img, cmap='gray', vmin=0, vmax=255); ax[2].set_title('Decoded (rec)'); ax[2].axis('off')
        ax[3].imshow(diff_img, cmap='gray', vmin=0, vmax=255); ax[3].set_title('Abs diff'); ax[3].axis('off')
        plt.tight_layout()
        plt.savefig(out_dir / "comparison_true_vs_rec.png")
        plt.close(fig)

        plt.imsave(out_dir / "diff.png", np.abs(dec_rec_img.astype(int) - plain_img.astype(int)).astype(np.uint8), cmap='gray', vmin=0, vmax=255)

        print(f"Saved outputs for {combo_name} in {out_dir}")

    print("\nAll combos finished.")
