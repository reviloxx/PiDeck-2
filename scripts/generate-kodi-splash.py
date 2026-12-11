#!/usr/bin/env python3
"""Regenerate PiDeck's version-free Kodi splash from upstream v22 artwork.

Dev-only helper (needs OpenCV + Pillow). Runtime PiDeck only copies the
committed JPEG under assets/app-defaults/kodi/media/splash.jpg.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

# Upstream media/splash.jpg on xbmc/xbmc master (v22 Piers art, PR #26462).
UPSTREAM_URL = (
    "https://raw.githubusercontent.com/xbmc/xbmc/master/media/splash.jpg"
)
UPSTREAM_SHA256 = (
    "b41eb8bc80ed4b8e4a05cc899de7d2f3f8427d25f873c736dfdb52b760b94acf"
)

_REPO = Path(__file__).resolve().parents[1]
_DEFAULT_OUT = _REPO / "assets" / "app-defaults" / "kodi" / "media" / "splash.jpg"


def _download(url: str, expected_sha256: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "pideck-splash"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != expected_sha256:
        raise SystemExit(
            f"Upstream splash checksum mismatch: got {digest}, expected {expected_sha256}"
        )
    return data


def _remove_version_badge(bgr: np.ndarray) -> np.ndarray:
    """Inpaint the glowing version trapezoid so only the logo + credits remain."""
    height, width = bgr.shape[:2]
    mask = np.zeros((height, width), np.uint8)
    # Trapezoid covering "v. 22.0 - RC" (not the KODI wordmark above it).
    points = np.array(
        [[818, 718], [1102, 718], [1070, 768], [850, 768]],
        dtype=np.int32,
    )
    cv2.fillPoly(mask, [points], 255)
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 15)))
    mask = cv2.GaussianBlur(mask, (15, 15), 0)
    _, mask = cv2.threshold(mask, 40, 255, cv2.THRESH_BINARY)

    patch = bgr.copy()
    rows, cols = np.where(mask > 0)
    y_min, y_max = int(rows.min()), int(rows.max())
    for y in range(y_min, y_max + 1):
        row_mask = mask[y] > 0
        if not row_mask.any():
            continue
        indices = np.where(row_mask)[0]
        c0, c1 = int(indices[0]), int(indices[-1])
        band_width = c1 - c0 + 1
        left = bgr[y, max(0, c0 - 8 - band_width) : c0 - 8]
        right = bgr[y, c1 + 8 : min(width, c1 + 8 + band_width)]
        below = bgr[min(height - 1, y + 55), c0 : c1 + 1]
        above = bgr[max(0, y - 40), c0 : c1 + 1]
        synth = np.zeros((band_width, 3), np.float32)
        weight = 0.0
        for sample in (left, right):
            if sample.shape[0] == band_width:
                synth += sample.astype(np.float32)
                weight += 1.0
            elif sample.shape[0] > 0:
                resized = cv2.resize(
                    sample, (3, band_width), interpolation=cv2.INTER_LINEAR
                ).reshape(band_width, 3)
                synth += resized.astype(np.float32)
                weight += 1.0
        synth += below.astype(np.float32)
        weight += 1.2
        synth += 0.5 * above.astype(np.float32)
        weight += 0.5
        synth /= weight
        patch[y, c0 : c1 + 1] = np.clip(synth, 0, 255).astype(np.uint8)

    feather = cv2.GaussianBlur(mask, (31, 31), 0).astype(np.float32) / 255.0
    feather = feather[:, :, None]
    result = (
        feather * patch.astype(np.float32) + (1.0 - feather) * bgr.astype(np.float32)
    ).astype(np.uint8)
    edge = cv2.morphologyEx(mask, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    return cv2.inpaint(result, edge, 3, cv2.INPAINT_TELEA)


def generate(*, source: Path | None, output: Path) -> None:
    if source is None:
        data = _download(UPSTREAM_URL, UPSTREAM_SHA256)
        with tempfile.NamedTemporaryFile(suffix=".jpg") as handle:
            handle.write(data)
            handle.flush()
            bgr = cv2.imread(handle.name)
    else:
        bgr = cv2.imread(str(source))
    if bgr is None:
        raise SystemExit("Unable to decode splash JPEG")

    cleaned = _remove_version_badge(bgr)
    rgb = cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB)
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb).save(
        output, format="JPEG", quality=90, optimize=True, progressive=True
    )
    print(f"Wrote {output} ({output.stat().st_size} bytes)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        help="Local upstream splash.jpg (skips download when set)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=_DEFAULT_OUT,
        help=f"Destination JPEG (default: {_DEFAULT_OUT})",
    )
    args = parser.parse_args(argv)
    generate(source=args.source, output=args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
