# lattice-lists

Static color and data lists served to the [Lattice](https://github.com/pixel-hallow/lattice) app at runtime via jsDelivr.

## Structure

One directory per list under `lists/`, each containing two files:

```
lists/
  html-named/
    data.json      # array of color objects
    manifest.json  # version metadata
  crayola/
    data.json
    manifest.json
```

## Consuming these lists

Consumers should reference a pinned git tag, never `main`:

```
https://cdn.jsdelivr.net/gh/pixel-hallow/lattice-lists@v0.1.0/lists/html-named/manifest.json
```

jsDelivr caches by ref. An unpinned branch reference defeats version-based reconciliation — the Lattice sync engine uses `listVersion` from `manifest.json` to decide whether a local cache is stale, and that check only works reliably when the remote ref is immutable.

## List organization

All lists live in a single repo (flat structure). If an individual list ever needs independent versioning or a separate release cadence, it can be extracted to its own repo without restructuring — consumers just update the `repo` field in the provider config. This was a deliberate choice to keep things simple during initial development.

## Crayola notice

The Crayola color names and hex approximations in this repo are community-sourced values ported from the maintainer's own prior MIT-licensed project. This does not grant any rights to the "Crayola" trademark, which belongs to Crayola LLC. The hex values are approximations and are not official Crayola color specifications.

## License

MIT — see [LICENSE](LICENSE).
