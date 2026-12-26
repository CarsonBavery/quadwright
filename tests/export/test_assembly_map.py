"""FR-35: a printable map of which part goes where."""

from shapely.geometry import MultiPolygon, Point, Polygon, box

from quadwright.export.assembly_map import (
    number_spot,
    part_list,
    part_number,
    write_assembly_map,
)
from quadwright.model import Kit, Part, Tier


def _part(number: int, footprint=None, ids=("way/1",), at=(10.0, 10.0)) -> Part:
    footprint = footprint or box(0, 0, 20, 12)
    return Part(f"part-{number:04d}", ids, footprint, 6.5, Tier.MERGE, at)


def _kit(*parts: Part, base=None) -> Kit:
    return Kit("example-university", base or box(0, 0, 200, 100), list(parts))


def test_fr35_part_number_is_the_file_name_s():
    assert part_number(_part(12)) == "12"
    assert part_number(_part(0)) == "0"


def test_fr35_list_gives_each_part_its_size_and_buildings():
    kit = _kit(_part(0, ids=("way/1", "way/2", "way/3")), _part(1, ids=("way/4",)))
    names = {"way/1": "Old Main", "way/2": "Old Main", "way/3": "Annex", "way/4": None}
    first, second = part_list(kit, names)
    assert "20.0 x 12.0 x 6.5" in first
    assert first.endswith("Old Main, Annex")
    assert second.endswith("unnamed (way/4)")


def test_fr35_unnamed_buildings_are_counted_beside_named_ones():
    kit = _kit(_part(0, ids=("way/1", "way/2", "way/3")))
    [entry] = part_list(kit, {"way/2": "Old Main"})
    assert entry.endswith("Old Main, and 2 unnamed")


def test_fr35_long_building_lists_wrap_without_losing_any():
    ids = tuple(f"way/{i}" for i in range(30))
    [entry] = part_list(_kit(_part(0, ids=ids)), {i: f"Hall {i}" for i in ids})
    lines = entry.splitlines()
    assert len(lines) > 1
    assert max(map(len, lines)) <= 104  # what fits across the page
    text = " ".join(" ".join(lines).split())
    assert all(f"Hall {i}" in text for i in ids)


def test_fr35_a_big_part_has_its_number_on_the_wood():
    l_shape = Polygon([(0, 0), (40, 0), (40, 8), (8, 8), (8, 40), (0, 40)])
    assert l_shape.contains(Point(number_spot(l_shape, "7", Polygon(), 3.0)))


def test_fr35_a_tiny_part_has_its_number_beside_it_clear_of_others():
    tiny = box(0, 0, 3, 3)
    x, y = number_spot(tiny, "7", Polygon(), 3.0)
    assert x > 3 and y == 1.5  # to the right when that's free
    x, y = number_spot(tiny, "7", box(4, -10, 14, 10), 3.0)
    assert x < 0 and y == 1.5  # otherwise to the left
    walled_in = box(-20, -20, 20, 20).difference(box(-0.5, -0.5, 3.5, 3.5))
    assert tiny.contains(Point(number_spot(tiny, "7", walled_in, 3.0)))


def test_fr35_writes_a_map_page_and_enough_list_pages(tmp_path):
    courtyard = box(0, 0, 30, 30).difference(box(8, 8, 22, 22))
    split = MultiPolygon([box(0, 0, 5, 5), box(8, 0, 14, 5)])
    parts = [_part(i) for i in range(60)] + [_part(60, courtyard), _part(61, split)]
    path = write_assembly_map(_kit(*parts), {}, tmp_path / "new" / "map.pdf", "a credit")
    pdf = path.read_bytes()
    assert pdf.startswith(b"%PDF")
    assert pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") == 3


def test_fr27_the_same_kit_gives_the_same_pdf(tmp_path):
    kit = _kit(_part(0), base=box(0, 0, 100, 200))  # a tall base, on a turned page
    one = write_assembly_map(kit, {}, tmp_path / "one.pdf", "a credit")
    two = write_assembly_map(kit, {}, tmp_path / "two.pdf", "a credit")
    assert one.read_bytes() == two.read_bytes()
    assert b"CreationDate" not in one.read_bytes()
