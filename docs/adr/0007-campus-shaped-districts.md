# ADR-0007: District kits on bases shaped around their buildings

Status: accepted
Date: 2026-12-26

## Context
At whole-campus scale (about 1:7000) a 3.175 mm bit is 22 m wide in real terms and can cut few of the pockets. A district at about 1:2700 fixes most of that, but a rectangular district slices through buildings at its edge (9 parts overhung on unc-charlotte), and every campus has a different shape.

## Decision
`campus.focus` names a rough area. The buildings centered in it are the starting set, and the base is drawn around them: a rim (default 10 mm) outside the outermost walls, with gaps up to about 40 mm between rims filled in. A building that ends up centered on the base joins the kit. One the outline only clips stays out and is named in the build output and `kit.json`. A building too small or too far away to share the base is left out and named. `target_size_mm` includes the rim.

## Consequences
Every building is in the kit whole or not at all, and each base has its campus's own outline. The set, scale and outline depend on each other, so they are solved by repeating until nothing changes. Rejected: adding every building the outline touches, because in a dense campus each one pulls in the next (uw-madison grew from 121 buildings at 1:2700 to 277 at 1:5700). Whole-campus kits keep their rectangle.
