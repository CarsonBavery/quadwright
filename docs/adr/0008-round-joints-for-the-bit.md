# ADR-0008: Round both halves of every joint to the bit

Status: accepted
Date: 2026-12-26

## Context
A round bit can't cut a sharp inside corner. Pockets come out with round corners, and tenons keep a fillet in each notch. Tenons drawn as the building's footprint therefore jammed: none fit on unc-charlotte or uw-madison.

## Decision
Carson chose rounding over dogbone cuts (2026-12-26). One outline, rounded at both kinds of corner to the bit's radius, makes the pocket, and the same outline shrunk by `clearance_mm` makes the tenon. The part above keeps its sharp outside corners, which hide the pocket, but its notches are drawn with the fillet the bit will leave. Wings too thin for the bit get no pocket and rest on the base. A part is dropped, as in ADR-0006, when the bit fits nowhere inside it; this replaces the bounding-box test, which let thin diagonal shapes through. Dowels are used only when the bit is no wider than their 3 mm holes. Every part gets an underside setup, since that is where the joint is.

## Consequences
District kits on flat bases pass `quadwright check`: 55 parts for unc-charlotte core, 76 for uw-madison core. The coupon is rounded the same way, so it tests the joint that is really used. More buildings are dropped at whole-campus scale (123 of 286 at unc-charlotte, up from 70), because the old test kept parts that could not be cut. Rounding makes the smallest tenons nearly circular, so some can twist in their pockets; the check warns about those. Rejected: dogbone cuts, which keep square corners but leave visible notches in the base.
