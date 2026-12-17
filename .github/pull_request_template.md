## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## Checklist

- [ ] `make lint test` passes
- [ ] **Contract:** `contract/openapi.json` is unchanged, or the diff is reviewed below
- [ ] **Migration:** none, or it is backward compatible with the previous release (expand first, contract later)
- [ ] CHANGELOG.md updated (for anything a consumer or operator would notice)

## Contract changes (if any)

<!-- Additive (new optional field, new endpoint) = minor release.
     Removed/renamed field, changed type, new required request field = breaking:
     needs a new major version and /api/v2, or an expand-and-contract plan.
     Tell every client team that pins the contract. -->
