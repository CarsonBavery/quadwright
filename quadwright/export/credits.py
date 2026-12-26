"""Who the map data came from (FR-36).

OpenStreetMap's license asks for a credit wherever its data ends up, and
a kit is made from its building outlines. The credit goes in each output
folder and on the pictures, since those get passed around without the README.
"""

from __future__ import annotations

OSM_CREDIT = "Map data © OpenStreetMap contributors, openstreetmap.org/copyright"
LIDAR_CREDIT = "Elevation data: USGS 3D Elevation Program (3DEP)"


def credit_line(uses_lidar: bool) -> str:
    """The credit on one line, for a picture or a file's own notes."""
    return f"{OSM_CREDIT}. {LIDAR_CREDIT}." if uses_lidar else f"{OSM_CREDIT}."


def build_credits(kit_name: str, uses_lidar: bool) -> str:
    """The text of CREDITS.txt, which should stay with the kit wherever it goes."""
    lines = [
        f"{kit_name}: a campus kit made with Quadwright.",
        "",
        "Please keep this file with the kit, or put these credits on its packaging.",
        "",
        OSM_CREDIT,
        "The map data is available under the Open Database License (ODbL).",
    ]
    if uses_lidar:
        lines += ["", LIDAR_CREDIT]
    return "\n".join(lines) + "\n"
