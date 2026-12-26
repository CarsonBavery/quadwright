# Product report: from pipeline to product generator

Written 2026-12-26 against `8a3c633`, the tip of the open PR stack (#39 to #42),
because `main` is four PRs behind the real state of the work.

Since then: the check (step 1), district kits (step 3), joints that fit (step 4), files
for the first test cut (step 5, `quadwright testpiece`; not cut yet), terrain joinery
(step 6), and fixes B1 to B4 and B6 to B10 are done. The numbers below describe the kits before that work.

## Summary

The software side is in good shape. The kits it produces can't be built yet.

- **Every kit builds without errors, but almost none of it can be cut or assembled.**
  On unc-charlotte, the 3.175 mm bit can properly cut 25 of 109 pockets. No tenon
  fits its pocket once the bit's round corners are counted.
- **The main cause is scale, not code.** Fitting a whole campus on a 450 x 300 mm
  plate makes the bit 22 m wide in real terms. A district kit at 1:2500, with the
  same bit, makes 45 of 53 pockets cuttable.
- **The fit problem has a tested fix.** Rounding each joint outline to the bit
  radius, on both inside and outside corners, made all 45 of those tenons fit.
- **Nothing checks for any of this.** STLs pass because they're watertight, which
  says nothing about whether a mill can make them.

**Recommendation:** make a district kit the product. Build the manufacturability
check first, then fix the joints, then cut one small real kit. Leave roofs and ML
until after that.

## What was tested

- Lint, formatting and all 202 tests pass on the stack tip.
- Both real campuses were built with real OSM footprints (taken from Overture Maps,
  which republishes OSM). The part counts matched #40's: 286 buildings, 109 parts, 70 dropped.
- LIDAR tiles weren't reachable, so these builds used flat bases. Terrain findings
  come from reading the code and from synthetic ground data.
- Nothing has been checked against real wood. "Cuttable" below means the bit fits
  everywhere in one connected pocket and reaches at least 90% of its area.

## What works well

- Clear stages, documented units, and decisions recorded in ADRs.
- Strict config validation, and a LIDAR fetch that refuses partial data.
- All 109 UNC and 158 Madison part STLs are watertight single bodies, as is each flat base.
- Builds are fast: 3 to 4 seconds per campus on a flat base.

## Problem areas

### A. The kit can't be made (blocks everything else)

| # | Problem | Evidence | Where |
| --- | --- | --- | --- |
| A1 | Most pockets can't be cut with the configured bit | UNC: 25 of 109 cuttable, and in 45 the bit doesn't fit at all. Madison: 22 of 158, and 73 | `parts/merge.py` `narrower_than_tool` measures the bounding box, so thin L-shapes and diagonals pass |
| A2 | No tenon fits its pocket | 0 of 106 (UNC) and 0 of 152 (Madison). A square corner overlaps by 0.45 mm. 0.15 mm of clearance doesn't absorb that | `joinery/tenons.py`, `joinery/cut.py` |
| A3 | Terrain bases get no pockets | Both real campuses use terrain, so neither has working joinery | `cli.build` |
| A4 | Setup sheets leave out the underside | The tenon is narrower than the part above it, so a top-only setup can't reach it. `Setup.face_up` has no "bottom" option | `parts/setups.py`, `model.py` |
| A5 | Dowel holes are smaller than the bit | 3.0 mm hole, 3.175 mm bit | `joinery/cut.py` |
| A6 | Merged buildings can be joined by a strip the bit can't cut | Bridges are about 0.5 mm wide. In a test, the pocket came out as two separate pockets | `parts/merge.py` `group_footprint` |
| A7 | Some walls between pockets are very thin | 4 on UNC and 28 on Madison are under 1 mm. Anything over the 0.5 mm merge gap is allowed | `tiers.merge_gap_mm` |

M18 in the roadmap covers rounding the pocket's inside corners. That isn't enough:
L-shaped tenons have inside corners too. With only the pocket side handled, 10 of
45 tenons fit in the UNC district test. With both sides handled, 45 of 45 did.

### B. The output is wrong, with no warning

| # | Problem | Evidence | Where |
| --- | --- | --- | --- |
| B1 | Terrain sits half a cell off from the buildings | About 11 m real, 1.6 mm on the model. Cell averages belong to cell centers but are placed at corners | `resolve/terrain.py`, `mesh/terrain.py` |
| B2 | Terrain base is smaller than the campus outline | By up to one cell (3.2 mm). `kit.json` still records the full outline | `resolve/terrain.py` |
| B3 | Gaps in terrain can be filled from the opposite edge of campus | `np.roll` wraps around. In a test, a cell beside 10 m ground was filled with 100 m | `_fill_empty_cells` |
| B4 | `model.png` shows a false hole in flat bases | Visible on the UNC flat build: matplotlib mis-sorts the few large triangles | `geo/render.py` |
| B5 | The preview doesn't match the parts | Merged parts are milled to their tallest building, but the preview shows each at its own height. 148 UNC buildings are in merged parts. Its title also counts dropped buildings | `export/scene.py`, `cli.py` |
| B6 | Rebuilding leaves old parts behind | A 79-part rebuild left 109 STLs in the folder | `cli.build` |
| B7 | Changing `bbox` or `boundary_query` keeps using old cached data | Moving the bbox by a full degree still built the same 109 parts | `sources/osm.py` |
| B8 | A missing boundary file turns off campus filtering | UNC went from 286 buildings to 789 | `cli._load_campus_buildings` |
| B9 | Bad height tags get through | `nan`, `inf` and `-5` are accepted. `0` gives a zero height, which can't be extruded | `resolve/heights.py` |
| B10 | A landmark's tier override can be ignored | In a merged part, only the first named building is checked | `parts/merge.py` `_group_tier` |

### C. Not yet usable as a product

- **Config options that do nothing.** `tool.type: v_bit`, `roofs.engine: ml` and a
  made-up base wood all validate, then have no effect. An unknown building wood
  validates, then crashes the build.
- **`kit.json` isn't a real contract yet.** Nothing reads it. It has no schema
  version, units, scale, tool, pocket depth or source-data dates, so a kit can't be reproduced from it.
- **You couldn't assemble a kit from the box.** Parts have no engraved IDs, there's no
  assembly map, and part numbers can change between builds.
- **No production planning.** Nothing lays parts out on stock, holds them while they're
  cut, or estimates material, time or cost.
- **It only runs from the repo folder**, because `configs/` and `data/` are relative paths.
- **No attribution in the outputs.** OSM's license requires credit, and only the README has it.
  Before selling kits, also check each university's rules on using its name.
- **Tiers say little at this scale.** 72 of 109 UNC parts are labeled MERGE, though that tier no longer
  merges anything. ROTATED needs a building about 296 m tall.
- **Loose engineering ends.** Pyright reports 33 errors in the package and isn't in CI.
  Dependencies have no lockfile. `cli.build` handles the whole pipeline in one long function.
  Two finished functions still say `TODO(you)`.

## Which scale to build at

Cuttable pockets out of total parts, on a flat base:

| Kit | 3.175 mm bit | 1.59 mm bit |
| --- | --- | --- |
| UNC whole campus, 1:7000 (today) | 25 of 109 | 70 of 145 |
| UNC district, 1:2500 | **45 of 53** | 48 of 56 |
| Madison whole campus, 1:9600 (today) | 22 of 158 | 76 of 246 |
| Madison district, 1:2500 | **58 of 77** | 69 of 84 |

Each district is the 1125 x 750 m window containing the most building area, on the
same 450 x 300 mm plate. Changing scale helps far more than changing the bit, and
district kits have about half as many parts to make. The remaining uncuttable
parts still need a rule: simplify, engrave or drop.

## Plan

This reorders `ROADMAP.md` rather than replacing it. Each step ends with a test you can run.

| Step | Work | Done when |
| --- | --- | --- |
| 0. Land the stack | Merge #39, #40, #41, #42 in order | `main` matches the real state |
| 1. Add the check (M15) | `load_kit()`, a versioned `kit.json`, and `quadwright check` run at the end of `build`. Start with rules for A1 to A7 | Today's UNC kit fails with a list matching this report |
| 2. Fix silent errors | B1 to B10, one small PR each, with a test that fails first | Every B item has a regression test |
| 3. District kits (M21, moved up) | `campus.focus` in the config, plus one UNC district | UNC district builds at 1:2500 |
| 4. Joints that fit (M18, widened) | One tool-aware outline used for both tenon and pocket. Add the bottom setup. Replace or resize dowels | District passes `check` on a flat base |
| 5. **Cut something real** | The coupon, then 3 to 5 parts and a small base | Parts seat by hand, and `clearance_mm` is measured |
| 6. Terrain joinery (M17) | A flat pad and pocket under each part | Terrain district passes `check` |
| 7. Make it a kit | Engraved IDs, assembly map, per-setup STLs, stock layout, attribution, one output folder per build | Someone else can assemble it without help |
| 8. Prove it repeats (M20) | End-to-end CI test on a mini-campus, then a second and third campus | A new campus passes using only a YAML file |
| 9. More detail (M22 to M26) | Stepped heights, then measured roofs, then ML | Still passes `check` |

Two changes from the current roadmap matter most:

- **District kits come before terrain and roofs**, because no amount of roof work survives at 1:7000.
- **A real cut comes before more features.** The roadmap assumes real cuts "only replace
  placeholder numbers". A2 and A4 are design problems a first cut would have exposed,
  so there may be others. No mill is needed: a makerspace or CNC service can do it.

## How we should work

1. **Judge kits, not STLs.** Each PR that touches geometry reports `check` results for UNC
   and Madison, before and after. "Watertight" stops counting as proof.
2. **Turn each problem into a rule.** When something can't be made, add it to `check` first, then fix it.
3. **Fail loudly.** Unsupported options, missing boundaries and bad tags should stop the build with a hint.
4. **Keep PR stacks short.** Merge before stacking a third. Four are open now, and the docs on `main` are out of date as a result.
5. **Track a few numbers:** % of parts passing, buildings dropped, parts per kit, and manual fixes per new campus.
6. **Keep the roadmap as the one plan.** If you agree with this order, update `ROADMAP.md` and treat this file as a dated snapshot.

## Decisions for Carson

| Decision | Recommendation |
| --- | --- |
| What is the product? | A district kit at about 1:2500. Keep whole-campus as a preview, or as a one-piece carved relief with no joints |
| How should corners be handled? | Round both tenon and pocket. It changed the median footprint area by 2.3%, and avoids visible dogbone cuts |
| What about parts that still can't be cut? | Simplify the outline first, then drop and list whatever remains |
| How deep should tenons be? | Decide after step 5. Kits use 2 mm but the coupon tests 10 mm, so it won't show how a 2 mm joint holds |
| Who makes the first test cut? | A makerspace or CNC service, using the coupon plus 3 to 5 parts |
