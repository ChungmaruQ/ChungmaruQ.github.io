"""Convert a photograph to the six inks used by the reTerminal E1002."""

import argparse
from functools import lru_cache
from itertools import combinations, product
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps


# Each entry still selects its intended ink after ESPHome's RGB565 decode and
# Spectra E6 native-color conversion. RGB values also approximate those inks
# when reviewing the PNG on a screen.
INKS = np.array([
    [20, 22, 19],     # Black
    [28, 78, 155],    # Blue
    [188, 47, 32],    # Red
    [42, 136, 47],    # Green
    [232, 180, 48],   # Yellow
    [255, 255, 255],  # White
], dtype=np.uint8)
GRID = 32
FRAME_SIZE = (800, 480)


def linearize(rgb):
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def oklab(rgb):
    cone = np.cbrt(np.einsum("ni,ij->nj", rgb, np.array([
        [0.4122214708, 0.2119034982, 0.0883024619],
        [0.5363325363, 0.6806995451, 0.2817188376],
        [0.0514459929, 0.1073969566, 0.6299787005],
    ])))
    return np.einsum("ni,ij->nj", cone, np.array([
        [0.2104542553, 1.9779984951, 0.0259040371],
        [0.7936177850, -2.4285922050, 0.7827717662],
        [-0.0040720468, 0.4505937099, -0.8086757660],
    ]))


@lru_cache(maxsize=1)
def mixture_lookup():
    """Map a small RGB grid to mixtures of up to three real panel inks."""
    fractions = 8
    weights = []
    for count in (1, 2, 3):
        for inks in combinations(range(len(INKS)), count):
            for cuts in combinations(range(1, fractions), count - 1):
                mixture = np.zeros(len(INKS), dtype=np.float32)
                mixture[list(inks)] = np.diff((0, *cuts, fractions)) / fractions
                weights.append(mixture)
    weights = np.array(weights)
    linear_palette = linearize(INKS / 255)
    ink_space = oklab(linear_palette)
    mixture_space = oklab(np.einsum("ni,ij->nj", weights, linear_palette))
    scale = np.array([1.0, 1.36, 1.36])
    mixtures = (mixture_space * scale).astype(np.float32)
    mixture_lengths = np.einsum("ij,ij->i", mixtures, mixtures)

    # Favor similar inks when they reproduce the same color. This prevents
    # high-contrast colored speckles in surfaces that should look quiet.
    mean_ink_lightness = np.einsum("ni,i->n", weights, ink_space[:, 0])
    lightness_variance = np.einsum("ni,i->n", weights, ink_space[:, 0] ** 2) - mean_ink_lightness ** 2
    complementary = weights[:, 1] * weights[:, 4] + weights[:, 2] * weights[:, 3]
    penalty = (0.026 * lightness_variance + 0.045 * complementary).astype(np.float32)

    positions = np.array(list(product(range(GRID), repeat=3))) / (GRID - 1)
    red, green, blue = positions.T
    # Avoid reconstructing a near-neutral wall from conflicting color dots
    # just because their average is a close match. Preserve the source hue in
    # colored regions, and let yellow carry the warm highlights.
    red_signal = np.clip((red - green - 0.055) / 0.22, 0, 1)
    green_signal = (np.clip((green - red + 0.008) / 0.11, 0, 1) *
                    np.clip((green - blue + 0.022) / 0.075, 0, 1))
    blue_signal = np.clip((blue - np.maximum(red, green) - 0.010) / 0.18, 0, 1)
    yellow_signal = (np.clip((red - blue - 0.025) / 0.14, 0, 1) *
                     np.clip((green - blue + 0.015) / 0.12, 0, 1))
    hue_penalties = np.column_stack([
        np.zeros(len(positions)), 0.030 * (1 - blue_signal),
        0.031 * (1 - red_signal), 0.026 * (1 - green_signal),
        0.020 * (1 - yellow_signal), np.zeros(len(positions)),
    ]).astype(np.float32)
    targets = oklab(linearize(positions))
    targets[:, 0] += 0.105 * (1 - targets[:, 0]) ** 2
    targets[:, 1:] *= 1.27
    targets = (targets * scale).astype(np.float32)
    chosen = []
    for start in range(0, len(targets), 768):
        block = targets[start:start + 768]
        costs = mixture_lengths + penalty - 2 * np.einsum("ij,kj->ik", block, mixtures)
        costs += np.einsum("ij,kj->ik", hue_penalties[start:start + len(block)], weights)
        chosen.append(np.argmin(costs, axis=1))
    return np.cumsum(weights[np.concatenate(chosen)], axis=1)


@lru_cache(maxsize=1)
def dispersed_thresholds():
    """Build a repeatable mask that spreads individual dots across midtones."""
    side = 64
    rng = np.random.default_rng(1002)
    coordinates = np.minimum(np.arange(side), side - np.arange(side))
    kernel = np.exp(-(coordinates[:, None] ** 2 + coordinates[None, :] ** 2) / 5.12)
    kernel_fft = np.fft.rfft2(kernel)
    dots = rng.random((side, side)) < 0.5

    def density(points):
        return np.fft.irfft2(np.fft.rfft2(points) * kernel_fft)

    def placed_at(offset):
        row, column = divmod(offset, side)
        return np.roll(kernel, (row, column), axis=(0, 1))

    energy = density(dots)
    # Exchange the densest dot and largest void until their locations agree.
    for _ in range(side * side):
        cluster = int(np.argmax(np.where(dots, energy, -np.inf)))
        dots.flat[cluster] = False
        energy -= placed_at(cluster)
        void = int(np.argmin(np.where(dots, np.inf, energy)))
        dots.flat[void] = True
        energy += placed_at(void)
        if cluster == void:
            break

    ranks = np.empty_like(energy)
    initial_count = int(dots.sum())
    low_dots, low_energy = dots.copy(), energy.copy()
    for rank in range(initial_count - 1, -1, -1):
        cluster = int(np.argmax(np.where(low_dots, low_energy, -np.inf)))
        ranks.flat[cluster] = rank
        low_dots.flat[cluster] = False
        low_energy -= placed_at(cluster)
    for rank in range(initial_count, side * side):
        void = int(np.argmin(np.where(dots, np.inf, energy)))
        ranks.flat[void] = rank
        dots.flat[void] = True
        energy += placed_at(void)
    return (ranks + 0.5) / ranks.size


def convert(photo):
    frame = ImageOps.fit(ImageOps.exif_transpose(photo).convert("RGB"), FRAME_SIZE,
                         Image.Resampling.LANCZOS)
    source = np.asarray(frame.filter(ImageFilter.GaussianBlur(0.45)), dtype=np.uint16)
    red, green, blue = np.moveaxis((source * (GRID - 1) + 127) // 255, -1, 0)
    mixture = mixture_lookup()[(red * GRID + green) * GRID + blue]
    mask = dispersed_thresholds()
    y, x = np.indices(source.shape[:2])
    threshold = mask[y % mask.shape[0], x % mask.shape[1]]
    ink_index = np.sum(threshold[:, :, None] >= mixture, axis=2)
    return Image.fromarray(INKS[ink_index])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    with Image.open(args.source) as photo:
        convert(photo).save(args.destination)


if __name__ == "__main__":
    main()
