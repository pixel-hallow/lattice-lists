# Contributing to lattice-lists

## Schema contract

Every list is a directory under `lists/` containing exactly two files.

### `data.json`

An array of objects. The base shape every list must provide:

```json
[
  { "name": "string", "hex": "#RRGGBB" }
]
```

Additional fields are allowed — for example, `html-named` includes a `cat` field for color category. Adding extra fields is fine. Removing or renaming `name` or `hex` from existing entries is a breaking change and requires a major `listVersion` bump with a note in the PR.

Hex values must be uppercase 6-digit format with a leading `#` (e.g. `#FFC0CB`, not `#ffc0cb` or `ffc0cb`).

### `manifest.json`

```json
{
  "schemaVersion": "1.0.0",
  "listVersion": "YYYY.N.N",
  "updatedAt": "ISO-8601 timestamp"
}
```

`listVersion` **must change** whenever `data.json` changes. The Lattice sync engine compares `listVersion` against the locally cached version to decide whether to re-fetch. If you update `data.json` without bumping `listVersion`, clients will silently stay on stale data.

`schemaVersion` tracks the shape of `manifest.json` itself, not the list data.

An optional `checksum` field (SHA-256 of `data.json`) may be added for integrity verification.

## Licensing

**Do not include proprietary or trademarked color-matching data without a confirmed license.** Pantone color data is trademarked and was deliberately excluded from this repo — do not reintroduce it, even via a PR that looks like "just adding hex values." A Pantone-matching system requires a commercial license.

The Crayola names and hex values already present here are community-sourced approximations ported from the maintainer's prior MIT-licensed project. They are covered by this repo's MIT license. This does not grant rights to the "Crayola" trademark.

When adding a new list, include a comment in your PR describing the source of the data and confirming it is either original work, public domain, or under a compatible open license.

## Adding a new list

1. Create `lists/<list-id>/data.json` and `lists/<list-id>/manifest.json`.
2. Set `listVersion` to something that makes sense for the data's provenance (e.g. `"2024.1.0"` for data current as of 2024).
3. Open a PR with a description of the source and license.

## Updating an existing list

1. Edit `data.json`.
2. Bump `listVersion` in `manifest.json` and update `updatedAt`.
3. Open a PR describing what changed.

## Releases and tags

Maintainers cut a new semver tag after merging changes. Consumers pin to a tag — they will not see your changes until a new tag is pushed and their config is updated.
