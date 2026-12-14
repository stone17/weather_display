import logging

import numpy as np
from PIL import Image, ImageEnhance
from enum import Enum
from typing import List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

# --- HARDWARE PALETTE DEFINITIONS (Source of Truth) ---
PALETTE_ACEP_7_RGB_modified = [
    (25, 30, 33),    # 0: Black (#191E21)
    (241, 241, 241), # 1: White (#F1F1F1)
    (83, 164, 40),   # 2: Green (#53A428)
    (49, 49, 143),   # 3: Blue (#31318F)
    (210, 14, 19),   # 4: Red (#D20E13)
    (243, 207, 17),  # 5: Yellow (#F3CF11)
    (184, 94, 28)    # 6: Orange (#B85E1C)
]

PALETTE_ACEP_7_RGB = [
    (0, 0, 0),       # Black
    (255, 255, 255), # White
    (0, 255, 0),     # Green
    (0, 0, 255),     # Blue
    (255, 0, 0),     # Red
    (255, 255, 10),  # Yellow
    (240, 140, 10)   # Orange
]

PALETTE_SPECTRA_6_RGB = [
    (0, 0, 0),       # 0: Black 
    (255, 255, 255), # 1: White 
    (255, 255, 0),   # 2: Yellow 
    (255, 0, 0),     # 3: Red 
    (0, 0, 255),     # 4: Blue (Requires hardware shift to 0x05)
    (0, 255, 0),     # 5: Green (Requires hardware shift to 0x06)
]

class DitherMethod(Enum):
    NONE = "none"
    FLOYD_STEINBERG = "floyd_steinberg"          # Standard PIL (Euclidean)
    FLOYD_STEINBERG_REDMEAN = "floyd_steinberg_redmean" # Custom (Redmean Weighted)
    BAYER_2 = "bayer_2"                 
    BAYER_4 = "bayer_4"                 
    STUCKI = "stucki"                   
    JARVIS = "jarvis"                   
    BURKES = "burkes"                   
    SIERRA3 = "sierra3"                 

class DitherProcessor:
    def __init__(self, palette: List[Tuple[int, int, int]] = PALETTE_ACEP_7_RGB):
        self.palette_rgb = palette
        self._palette_image = self._create_palette_image(palette)
        # Pre-calculate numpy palette for vectorized operations
        self._palette_np = np.array(palette, dtype=np.float32)
        pal_spread = np.max(self._palette_np, axis=1) - np.min(self._palette_np, axis=1)
        neutral_indices = [i for i, s in enumerate(pal_spread) if s <= 12.0]
        self._neutral_indices = neutral_indices if len(neutral_indices) >= 2 else None

    def _create_palette_image(self, palette: List[Tuple[int, int, int]]) -> Image.Image:
        """Creates a PIL P-mode image for native quantization."""
        flat_palette = [c for rgb in palette for c in rgb]
        full_palette = flat_palette + [0] * (768 - len(flat_palette))
        img = Image.new('P', (1, 1))
        img.putpalette(full_palette)
        return img

    def _get_bayer_matrix(self, size: int) -> np.ndarray:
        """Generates Bayer matrix for ordered dithering."""
        if size == 2:
            return np.array([[0, 2], [3, 1]]) / 4.0
        elif size == 4:
            m2 = np.array([[0, 2], [3, 1]])
            m4 = np.block([[4 * m2, 4 * m2 + 2], [4 * m2 + 3, 4 * m2 + 1]])
            return m4 / 16.0
        return np.array([[0]])

    def _find_closest_palette_index_vectorized(self, pixel_array: np.ndarray) -> np.ndarray:
        """Fast numpy-based nearest color finding."""
        pixels = pixel_array[:, :, np.newaxis, :]  # (H, W, 1, 3)
        palette = self._palette_np[np.newaxis, np.newaxis, :, :]  # (1, 1, N, 3)
        diff = pixels - palette
        dist_sq = np.sum(diff**2, axis=3)  # (H, W, N)
        return np.argmin(dist_sq, axis=2).astype(np.uint8)

    def _apply_ordered_dither(self, img: Image.Image, matrix_size: int) -> Image.Image:
        """Applies Bayer ordered dithering."""
        img_np = np.array(img, dtype=np.float32)
        h, w, _ = img_np.shape
        
        bayer = self._get_bayer_matrix(matrix_size)
        tiled_bayer = np.tile(bayer, (h // matrix_size + 1, w // matrix_size + 1))
        threshold_map = tiled_bayer[:h, :w]
        
        spread = 32.0 
        noise = (threshold_map - 0.5) * spread
        noisy_img = np.clip(img_np + noise[:, :, np.newaxis], 0, 255)
        
        indices = self._find_closest_palette_index_vectorized(noisy_img)
        result = Image.fromarray(indices, mode='P')
        result.putpalette(self._palette_image.getpalette())
        return result

    def _neutral_mask(self, img: Image.Image) -> Optional[np.ndarray]:
        """True for achromatic source pixels (pure greys/black/white) that must not pick up chromatic confetti."""
        if not self._neutral_indices:
            return None
        arr = np.array(img, dtype=np.int16)
        return (np.max(arr, axis=2) - np.min(arr, axis=2)) <= 4

    def _apply_error_diffusion_custom(self, img: Image.Image, kernel_name: DitherMethod,
                                      neutral_mask: Optional[np.ndarray] = None) -> Image.Image:
        """Applies Error Diffusion kernels while keeping originally neutral greys pure Black/White."""
        kernels = {
            DitherMethod.FLOYD_STEINBERG: [
                (1, 0, 7/16),
                (-1, 1, 3/16), (0, 1, 5/16), (1, 1, 1/16)
            ],
            DitherMethod.STUCKI: [
                (1, 0, 8/42), (2, 0, 4/42),
                (-2, 1, 2/42), (-1, 1, 4/42), (0, 1, 8/42), (1, 1, 4/42), (2, 1, 2/42),
                (-2, 2, 1/42), (-1, 2, 2/42), (0, 2, 4/42), (1, 2, 2/42), (2, 2, 1/42)
            ],
            DitherMethod.JARVIS: [
                (1, 0, 7/48), (2, 0, 5/48),
                (-2, 1, 3/48), (-1, 1, 5/48), (0, 1, 7/48), (1, 1, 5/48), (2, 1, 3/48),
                (-2, 2, 1/48), (-1, 2, 3/48), (0, 2, 4/48), (1, 2, 3/48), (2, 2, 1/48)
            ],
            DitherMethod.BURKES: [
                (1, 0, 8/32), (2, 0, 4/32),
                (-2, 1, 2/32), (-1, 1, 4/32), (0, 1, 8/32), (1, 1, 4/32), (2, 1, 2/32)
            ],
             DitherMethod.SIERRA3: [
                (1, 0, 5/32), (2, 0, 3/32),
                (-2, 1, 2/32), (-1, 1, 4/32), (0, 1, 5/32), (1, 1, 4/32), (2, 1, 2/32),
                (-1, 2, 2/32), (0, 2, 3/32), (1, 2, 2/32)
            ]
        }
        
        kernel = kernels.get(kernel_name, kernels[DitherMethod.FLOYD_STEINBERG])
        pixels = np.array(img, dtype=np.float32)
        height, width, _ = pixels.shape
        palette = self._palette_np
        pal_r, pal_g, pal_b = palette[:, 0], palette[:, 1], palette[:, 2]
        n_colors = len(palette)
        neutral_idx = self._neutral_indices or []
        output_indices = np.zeros((height, width), dtype=np.uint8)

        for y in range(height):
            for x in range(width):
                old_r, old_g, old_b = float(pixels[y, x, 0]), float(pixels[y, x, 1]), float(pixels[y, x, 2])
                val_r = 255.0 if old_r > 255.0 else (0.0 if old_r < 0.0 else old_r)
                val_g = 255.0 if old_g > 255.0 else (0.0 if old_g < 0.0 else old_g)
                val_b = 255.0 if old_b > 255.0 else (0.0 if old_b < 0.0 else old_b)

                if neutral_mask is not None and neutral_mask[y, x]:
                    lum = 0.299 * val_r + 0.587 * val_g + 0.114 * val_b
                    best_idx = neutral_idx[0]
                    min_dist = 1e12
                    for i in neutral_idx:
                        dr, dg, db = lum - float(pal_r[i]), lum - float(pal_g[i]), lum - float(pal_b[i])
                        dist = dr * dr + dg * dg + db * db
                        if dist < min_dist:
                            min_dist = dist
                            best_idx = i
                    err_r = lum - float(pal_r[best_idx])
                    err_g = lum - float(pal_g[best_idx])
                    err_b = lum - float(pal_b[best_idx])
                else:
                    best_idx = 0
                    min_dist = 1e12
                    for i in range(n_colors):
                        dr, dg, db = val_r - float(pal_r[i]), val_g - float(pal_g[i]), val_b - float(pal_b[i])
                        dist = dr * dr + dg * dg + db * db
                        if dist < min_dist:
                            min_dist = dist
                            best_idx = i
                    err_r = old_r - float(pal_r[best_idx])
                    err_g = old_g - float(pal_g[best_idx])
                    err_b = old_b - float(pal_b[best_idx])

                output_indices[y, x] = best_idx

                for dx, dy, factor in kernel:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < width and 0 <= ny < height:
                        pixels[ny, nx, 0] += err_r * factor
                        pixels[ny, nx, 1] += err_g * factor
                        pixels[ny, nx, 2] += err_b * factor

        result = Image.fromarray(output_indices, mode='P')
        result.putpalette(self._palette_image.getpalette())
        return result

    def _floyd_steinberg_redmean(self, img: Image.Image,
                                 neutral_mask: Optional[np.ndarray] = None) -> Image.Image:
        """
        Optimized Redmean Floyd-Steinberg implementation.
        """
        pixels = np.array(img, dtype=np.float32)
        h, w, _ = pixels.shape
        indices = np.zeros((h, w), dtype=np.uint8)
        
        # Cache palette for speed
        pal = self._palette_np
        n_colors = len(pal)
        
        # Pre-extract channels
        pal_r = pal[:, 0]
        pal_g = pal[:, 1]
        pal_b = pal[:, 2]
        neutral_idx = self._neutral_indices or []

        for y in range(h):
            for x in range(w):
                old_r, old_g, old_b = pixels[y, x]
                
                # --- CLAMPING FIX ---
                # We must clamp the 'target' color for the distance calculation
                # to prevent negative weights (runaway artifacts).
                # We still use the unclamped 'old_r' for error calculation later.
                
                val_r = 255.0 if old_r > 255.0 else (0.0 if old_r < 0.0 else old_r)
                val_g = 255.0 if old_g > 255.0 else (0.0 if old_g < 0.0 else old_g)
                val_b = 255.0 if old_b > 255.0 else (0.0 if old_b < 0.0 else old_b)

                if neutral_mask is not None and neutral_mask[y, x]:
                    lum = 0.299 * val_r + 0.587 * val_g + 0.114 * val_b
                    best_idx = neutral_idx[0]
                    min_dist = 1e9
                    for i in neutral_idx:
                        dr, dg, db = lum - pal_r[i], lum - pal_g[i], lum - pal_b[i]
                        dist = dr * dr + dg * dg + db * db
                        if dist < min_dist:
                            min_dist = dist
                            best_idx = i
                    indices[y, x] = best_idx
                    new_r, new_g, new_b = pal[best_idx]
                    err_r, err_g, err_b = lum - new_r, lum - new_g, lum - new_b
                else:
                    # --- INLINED REDMEAN DISTANCE ---
                    best_idx = 0
                    min_dist = 1e9
                    
                    for i in range(n_colors):
                        rmean = (val_r + pal_r[i]) * 0.5
                        dr = val_r - pal_r[i]
                        dg = val_g - pal_g[i]
                        db = val_b - pal_b[i]
                        wr = 2.0 + (rmean * 0.00390625)
                        wb = 2.0 + ((255.0 - rmean) * 0.00390625)
                        dist = wr * (dr*dr) + 4.0 * (dg*dg) + wb * (db*db)
                        if dist < min_dist:
                            min_dist = dist
                            best_idx = i
                    # --------------------------------

                    indices[y, x] = best_idx
                    new_r, new_g, new_b = pal[best_idx]
                    
                    # Error is calculated against the UNCLAMPED value to preserve energy
                    err_r = old_r - new_r
                    err_g = old_g - new_g
                    err_b = old_b - new_b

                # Distribute Error (Floyd-Steinberg coefficients)
                # Right (7/16)
                if x + 1 < w:
                    pixels[y, x+1, 0] += err_r * 0.4375
                    pixels[y, x+1, 1] += err_g * 0.4375
                    pixels[y, x+1, 2] += err_b * 0.4375

                if y + 1 < h:
                    # Below Left (3/16)
                    if x - 1 >= 0:
                        pixels[y+1, x-1, 0] += err_r * 0.1875
                        pixels[y+1, x-1, 1] += err_g * 0.1875
                        pixels[y+1, x-1, 2] += err_b * 0.1875
                    
                    # Below (5/16)
                    pixels[y+1, x, 0] += err_r * 0.3125
                    pixels[y+1, x, 1] += err_g * 0.3125
                    pixels[y+1, x, 2] += err_b * 0.3125
                    
                    # Below Right (1/16)
                    if x + 1 < w:
                        pixels[y+1, x+1, 0] += err_r * 0.0625
                        pixels[y+1, x+1, 1] += err_g * 0.0625
                        pixels[y+1, x+1, 2] += err_b * 0.0625

        out_img = Image.fromarray(indices, mode='P')
        out_img.putpalette(self._palette_image.getpalette())
        return out_img

    def process(self, img: Image.Image, method: Union[DitherMethod, str] = DitherMethod.FLOYD_STEINBERG, saturation_boost: float = 1.0) -> Image.Image:
        """
        Quantizes the image to this processor's palette using the specified method.
        Accepts strings (from web config) or DitherMethod Enums.
        """
        # Handle string input from config
        if isinstance(method, str):
            try:
                method = DitherMethod(method.lower())
            except ValueError:
                logger.warning(f"Unknown dithering method '{method}', using Floyd-Steinberg.")
                method = DitherMethod.FLOYD_STEINBERG

        if img.mode != "RGB":
            img = img.convert("RGB")

        # Capture strictly neutral greys BEFORE saturation boost so grey UI fills never dither to rainbow inks.
        neutral_mask = self._neutral_mask(img)

        # 1. Boost Saturation
        if saturation_boost != 1.0:
            enhancer = ImageEnhance.Color(img)
            img = enhancer.enhance(saturation_boost)

        # 2. Select Method
        if method == DitherMethod.FLOYD_STEINBERG:
            return self._apply_error_diffusion_custom(img, DitherMethod.FLOYD_STEINBERG, neutral_mask=neutral_mask)
            
        elif method == DitherMethod.FLOYD_STEINBERG_REDMEAN:
            return self._floyd_steinberg_redmean(img, neutral_mask=neutral_mask)
            
        elif method == DitherMethod.NONE:
            return img.quantize(palette=self._palette_image, dither=Image.NONE)
            
        elif method in [DitherMethod.BAYER_2, DitherMethod.BAYER_4]:
            size = 2 if method == DitherMethod.BAYER_2 else 4
            return self._apply_ordered_dither(img, size)
            
        elif method in [DitherMethod.STUCKI, DitherMethod.JARVIS, DitherMethod.BURKES, DitherMethod.SIERRA3]:
            return self._apply_error_diffusion_custom(img, method, neutral_mask=neutral_mask)
            
        return self._apply_error_diffusion_custom(img, DitherMethod.FLOYD_STEINBERG, neutral_mask=neutral_mask)