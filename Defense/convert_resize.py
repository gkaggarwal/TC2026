#!/usr/bin/env python3
from PIL import Image
import numpy as np

# ------------ Settings ------------
INPUT_IMG = "Spider.png"             # original full image
OUTPUT_TXT = "spider_image_mem.txt"  # Verilog memory init file
OUTPUT_IMG = "spider_resized.png"    # resized preview
WIDTH, HEIGHT = 128, 64           # 128x64 = 8192 pixels
# ----------------------------------

def main():
    # Load and convert to grayscale
    img = Image.open(INPUT_IMG).convert("L")

    # Resize to match Verilog IMAGE_SIZE
    img_resized = img.resize((WIDTH, HEIGHT), Image.LANCZOS)

    # Save resized preview for visual check
    img_resized.save(OUTPUT_IMG)
    print(f"Saved resized preview as {OUTPUT_IMG} ({WIDTH}x{HEIGHT})")

    # Convert to numpy array
    arr = np.array(img_resized, dtype=np.uint8)

    # Flatten row-major
    flat = arr.flatten()

    # Write as hex (2-digit uppercase)
    with open(OUTPUT_TXT, "w") as f:
        for val in flat:
            f.write(f"{val:02X}\n")

    print(f"Saved memory file with {len(flat)} pixels to {OUTPUT_TXT}")

if __name__ == "__main__":
    main()
