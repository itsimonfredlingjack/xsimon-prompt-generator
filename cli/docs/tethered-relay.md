# Tethered Relay

**Tethered Relay** is the xsimon Signal Console mascot — a presentation-only
product identity element for the interactive home/start surface.

## Role

* Makes the idle console feel inhabited (like a product, not an empty log).
* Maps to three semantic presentation states: `idle`, `working`,
  `approval_required`.
* Does **not** participate in agent authority, permissions, tools, sessions,
  or model context.

## Artwork

* Unicode: fixed **6 × 13** terminal cells (measured with `wcwidth`).
* ASCII: fixed **6 × 15** terminal cells.
* Silhouette is constant across states; only receiver crown, sensor fill,
  signal band, and an external approval glyph may change.

## Configuration

```toml
[ui]
charset = "auto"   # auto | unicode | ascii
```

Environment: `XSIMON_CHARSET=auto|unicode|ascii`  
CLI: `xsimon --charset auto|unicode|ascii`

## Layout

* **Wide:** identity text + gap (≥4 cells) + mascot (measured, not hard-coded 80).
* **Narrow:** mascot stacked above text.
* **Very narrow:** omit full body; use compact `◇─ xsimon …` identity.

Active conversation uses compact signal indicators (`◆─ xsimon · …`), not the
full body.

## Prohibited deviations

Do not add eyes, mouth, smile, hands, waving limbs, square robot head, cloud
themes, or state-dependent body outline changes.

## Semantic boundary

Never persist mascot lines, frames, animation phase, or measured widths in
sessions, events, receipts, or model messages. Reconstruct from current
application status + terminal capabilities + config.
