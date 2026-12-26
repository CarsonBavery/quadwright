# ADR-0009: Flat landing pads in terrain bases

Status: accepted (the apron and wall sizes are placeholders)
Date: 2026-12-26

## Context
Parts have flat undersides, and a terrain base has no flat place to put them, so it got no joinery and buildings sank into slopes. Each part needs level ground with a pocket in it (FR-24).

## Decision
The base is cut flat under each part, level with the lowest ground the part covers, and the pocket goes into that pad at the usual depth. Pads reach one bit radius past the building, the least that lets the bit get all the way around any outline. A pad may not dig into what an uphill neighbor stands on, or the 1 mm of wall beside it. If the two are too close for that, the uphill part steps down to the lower level and is milled that much taller, so its roof stays at the right elevation. Slivers of ground under 1 mm between pads are shaved off.

## Consequences
District kits on hills pass `quadwright check`, which now compares each part with slices of the exported base instead of trusting the pads. Pads are never below the 23 mm floor, because no part's lowest ground is; pockets go 2 mm into it, as on flat bases. A narrow gutter shows on the uphill side of buildings. On steep ground a low building can end up lower than the hill beside it, which the check reports as `buried`. Tested on real footprints with invented hills, not yet with real LIDAR. Rejected: shaping each part's underside to the ground, which would need contoured undersides and pockets that match.
