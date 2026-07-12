"""Tests for textrun.diff — image comparison."""

from __future__ import annotations

from PIL import Image

from textrun.diff import compute_hash, images_differ, images_identical


def make_image(tmp_path, name, color=(255, 0, 0)):
    """Create a 500x500 image with a colored rectangle pattern for distinct hashes."""
    path = tmp_path / name
    img = Image.new("RGB", (500, 500), (255, 255, 255))
    pixels = img.load()
    for x in range(500):
        for y in range(500):
            if (x + y) % 2 == 0:
                pixels[x, y] = color
    img.save(path)
    return str(path)


class TestComputeHash:
    def test_returns_hash(self, tmp_path):
        path = make_image(tmp_path, "a.png")
        h = compute_hash(path)
        assert h is not None

    def test_invalid_path(self):
        h = compute_hash("/nonexistent/image.png")
        assert h is None


class TestImagesDiffer:
    def test_same_image(self, tmp_path):
        a = make_image(tmp_path, "a.png", (255, 0, 0))
        b = make_image(tmp_path, "b.png", (255, 0, 0))
        assert not images_differ(a, b, threshold=5)

    def test_different_images(self, tmp_path):
        a = make_image(tmp_path, "a.png", (255, 0, 0))
        b = make_image(tmp_path, "b.png", (0, 0, 255))
        assert images_differ(a, b, threshold=5)

    def test_nonexistent_returns_true(self):
        assert images_differ("/no/a.png", "/no/b.png")


class TestImagesIdentical:
    def test_same(self, tmp_path):
        a = make_image(tmp_path, "a.png", (100, 100, 100))
        b = make_image(tmp_path, "b.png", (100, 100, 100))
        assert images_identical(a, b)

    def test_different(self, tmp_path):
        a = make_image(tmp_path, "a.png", (0, 0, 0))
        b = make_image(tmp_path, "b.png", (255, 255, 255))
        assert not images_identical(a, b)
