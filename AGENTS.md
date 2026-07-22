# AGENTS.md — `pixel-hallow/lattice-lists`

Entry point for automated agents (and humans) working in this repo. This repo
holds **static list data only** (colors, display resolutions, etc.), served to
the Lattice app externally via jsDelivr. It contains no application code.

## Read first

1. `README.md` and `CONTRIBUTING.md` in this repo — list format and how to add
   or update a list.
2. The project-wide documentation hub lives in the sibling repo:
   `pixel-hallow/lattice` under `docs/` (ADRs, EARS specs, cross-repo agent
   conventions). When both repos are checked out side by side it is at
   `../lattice/docs/`; otherwise see it on GitHub.

## Non-negotiables (project-wide)

- **Licensing:** never add third-party trademarked or proprietary list data
  without confirming license status first. MIT/open datasets are fine;
  proprietary data (e.g. Pantone) is not. This is a standing project rule.
- **Accessibility (data form):** list data must carry the human-readable text
  (names, labels) an accessible rendering needs, and must not encode meaning in
  a way only surfaceable visually — see ADR-0001 in the hub
  (`pixel-hallow/lattice/docs/adr/0001-accessibility-compliance.md`),
  requirement scope for this repo.
- **Data, not code:** this repo stays data-only. Anything that needs logic
  belongs in `lattice` (app) or `lattice-services` (backend), not here.
