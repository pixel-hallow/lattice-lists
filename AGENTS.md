# lattice-lists (`pixel-hallow/lattice-lists`)

Static list data only (colors, display resolutions), served to the Lattice app by jsDelivr. No application code.

## Read first
- `README.md` and `CONTRIBUTING.md`: the list format and how to add a list.
- `../lattice-daily/docs/agents/standing-rules.md`. On GitHub it's under `pixel-hallow/lattice`.

## Rules for this repo
- **License first:** add only data whose license is confirmed open (MIT, CC0 and similar). Proprietary or trademarked sets such as Pantone stay out.
- **Accessible data:** every entry carries the human-readable name or label an accessible rendering needs (ADR-0001). Meaning never depends on a visual channel alone.
- **Data only:** logic belongs in `lattice` (the app) or `lattice-services`.
- **Releases are tags:**
  - The app pins a tag (`ref: "v0.1.0"` in `lattice/src/providers/syncRegistry.ts`).
  - Changed data reaches users only after a new tag, plus an app change that bumps the ref.
  - Tags are never moved.
