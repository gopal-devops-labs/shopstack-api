# ADR 0001: The OpenAPI document is the contract with clients, tested on both sides

- **Status:** Accepted
- **Date:** 2026-11-16

## Context

The API and its clients are built, versioned and released by different teams from different repositories. Nothing stops the API from changing a field a client relies on, and a client's hand-written fake of the API drifts from reality over time: its tests stay green while production breaks.

## Decision

1. **Provider (this repo)**
   - Generates its OpenAPI 3.1 document from the code and commits it as `contract/openapi.json`. A test fails when the file is out of date, so every contract change is a reviewable diff.
   - Tests that real responses, error responses included, validate against that document.
   - CI runs a breaking-change check (oasdiff) of every pull request against `main`.
2. **Consumers**
   - Pin a copy of the document from an API release tag, and validate the requests they send, and the responses their fake of this API returns, against it.
3. **Compatibility rules**
   - Additive changes (optional fields, new endpoints) are minor releases.
   - Removing or renaming fields, changing types, or adding required request fields is breaking. It needs a new major version and `/api/v2`, or expand-and-contract across releases.
   - The API is deployed before a client release that uses new fields.

## Consequences

- A breaking change shows up before production: first as a contract diff and a failed breaking-change check in the API pull request, then as failing client tests when a client pins the new version. A trial rename of `price` failed 11 client tests.
- Publishing the document found real drift at once: the generated document described 422 bodies the API never sent. Fixed in 1.0.0.

## Alternatives considered

- **Pact** (consumer-driven contracts with a Pact Broker and `can-i-deploy`): stronger, because the provider verifies its consumers' real expectations before release. It needs a broker service; a candidate for a later lab.
- **A client library published by the API team:** couples release cycles and needs a package feed.
- **End-to-end tests only:** slow, flaky, and they find problems after deploy rather than before.
