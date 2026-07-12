"""Image comparison using perceptual hashing (pHash)."""

from __future__ import annotations

import logging
from pathlib import Path

import imagehash
from PIL import Image

logger = logging.getLogger(__name__)


def compute_hash(image_path: str) -> imagehash.ImageHash | None:
    """Compute the perceptual hash of an image."""
    try:
        img = Image.open(image_path)
        return imagehash.phash(img)
    except Exception as exc:
        logger.error("Failed to compute hash for %s: %s", image_path, exc)
        return None


def images_differ(
    path_a: str,
    path_b: str,
    threshold: int = 5,
) -> bool:
    """Check if two images differ beyond a threshold.

    Args:
        path_a: Path to first image.
        path_b: Path to second image.
        threshold: Maximum hamming distance to consider images the same.

    Returns:
        True if images are different (distance > threshold).
    """
    hash_a = compute_hash(path_a)
    hash_b = compute_hash(path_b)

    if hash_a is None or hash_b is None:
        logger.warning("Could not compute hashes, assuming images differ")
        return True

    distance = hash_a - hash_b
    logger.debug("Image hash distance: %d (threshold: %d)", distance, threshold)
    return distance > threshold


def images_identical(path_a: str, path_b: str, threshold: int = 2) -> bool:
    """Check if two images are essentially identical."""
    return not images_differ(path_a, path_b, threshold)
