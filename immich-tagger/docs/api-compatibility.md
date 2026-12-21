# Immich API findings

Verified API contract: Immich 3.4.2. The application uses supported HTTP APIs only, with no database or filesystem access to Immich.

Sources: [versioned OpenAPI](https://github.com/immich-app/immich/blob/v3.4.2/open-api/immich-openapi-specs.json), [search service](https://github.com/immich-app/immich/blob/v3.4.2/server/src/services/search.service.ts), [query builders](https://github.com/immich-app/immich/blob/v3.4.2/server/src/utils/database.ts), [tag service](https://github.com/immich-app/immich/blob/v3.4.2/server/src/services/tag.service.ts).

| Capability | Implementation and limits |
| --- | --- |
| Version | `GET /server/version`; version family checked before processing |
| Key permissions | `GET /api-keys/me`; no extra permission needed on 3.4.2 |
| Ownership | `GET /users/me`, then require matching asset `ownerId`; search may include partner results so every returned asset is checked |
| Tag paths | `GET /tags`: authoritative `value` full path, ID and optional `parentId` |
| Asset search | `POST /search/metadata`, structured `filter`, `size <= 1000`, `withExif:false`, `withPeople:false`, `withStacked:true` |
| Pagination | `nextCursor` -> `cursor`; current server encodes offsets; complete each query before any mutation |
| Stable order | `orderBy:{field:fileCreatedAt,direction:desc}`; server adds asset ID tie-break in the same direction |
| Safe visibility | Explicit `visibility.in:[archive,timeline]`, `trashedAt.eq:null`; inspect response safety fields too |
| Type/favorite/external | `type.eq`, `isFavorite.eq`, `libraryId.eq/ne:null` |
| Tag all/any/none | Supported on `filter.tagIds`; native matching expands ancestors to descendants |
| Exact parent association | Bulk search cannot express it. Use candidate asset details (`GET /assets/{id}`) and direct `tags` IDs only when needed |
| Lightweight ID-only results | No supported metadata search option; discard unneeded response data page by page, retaining IDs |
| Boolean combinations | Root AND with a single OR of flat branches; additional required-any groups use bounded candidate discovery + batched ID intersections |
| Bulk ID selection | No `id.in`; use one OR of `id.eq` branches, at most 100 per validation request |
| Create tag | `POST /tags` with `name`, optional `parentId`; create destination paths only in live mode |
| Associate | `PUT /tags/{id}/assets` with `ids`; inspect every per-asset `success` result |
| Dissociate | `DELETE /tags/{id}/assets` with `ids`; never call global tag or asset deletion |
| Mobile sync | `POST /sync/stream` exists, but documented `SyncEntityType` lacks tag-association entities; not used |
| Timestamps | `updatedAt` is an asset-row timestamp, not a reliable tag-association change signal; not used as a tag cursor |
| Metadata effects | Tag service updates EXIF tag metadata; downstream metadata/sidecar jobs are server/workflow dependent |

Complete reconciliation uses exact server differences whenever expressible; its correctness does not require retrieving every already-correct record. Search response asset `tags` is optional and is omitted by the standard search projection, so absence is never interpreted as an empty tag list.

Startup probes the version, identity, permissions, cursor response shape and configured structured predicate shape. It does not claim to verify actual write access by mutating a sample asset. Version acceptance is limited to 3.2.x–4.x. The 4.0.0 read-only version, identity, permission and structured search probes passed; write behavior has not been tested on production. A future incompatible API response must fail closed rather than trigger a broad mutation.
