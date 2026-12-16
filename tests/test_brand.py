"""Packaged HA custom-brand images are valid, correctly sized PNGs."""

import struct
from pathlib import Path


def test_brand_assets_have_expected_dimensions():
    root = Path(__file__).parents[1] / "custom_components" / "roborock_routines" / "brand"
    for theme in ("", "dark_"):
        for kind, size in [("icon", (256, 256)), ("logo", (512, 128))]:
            for suffix, scale in [("", 1), ("@2x", 2)]:
                data = (root / f"{theme}{kind}{suffix}.png").read_bytes()
                assert data[:8] == b"\x89PNG\r\n\x1a\n"
                assert struct.unpack(">II", data[16:24]) == tuple(n * scale for n in size)


def test_brand_vectors_share_the_sidebar_glyph_and_center_it():
    import re
    import xml.etree.ElementTree as ET

    root = Path(__file__).parents[1] / "custom_components" / "roborock_routines"
    source = (root / "www" / "icons.js").read_text()
    path = re.search(r'ROUTINE_ICON_PATH\s*=\s*"([^"]+)"', source).group(1)
    for file in (root / "brand").glob("*.svg"):
        mark = ET.parse(file).find(".//{http://www.w3.org/2000/svg}path")
        assert mark is not None
        assert mark.attrib["d"] == path
        assert mark.attrib["transform"] == "translate(20 20) scale(9)"
