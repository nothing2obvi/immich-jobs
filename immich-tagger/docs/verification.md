# Verification

The automated suite uses a mocked HTTP transport and an indexed in-memory server double. The double models native tag searches expanding descendants and asset-detail responses containing direct associations. Tests never mutate a live Immich library.

Validated behavior includes exact and descendant tag filters (including simultaneous parent and child assignments), all/any/negative filters, ownership and visibility safety, read-only dry-run transport, missing destinations, reentry, add-only mode, dependent/disabled rules, full retries, request throttling, cursor failures, partial retrieval/mutations, atomic state replacement, corrupted checkpoints, configurable fixed-delay scheduling, and process locks.

A simulated library contains **200,481** assets. The initial live-mode simulation assigns all destinations in bulk, then subsequent routine cycles measure shrinking unchanged queues. The saved [benchmark data](benchmark.json) records request counts and wall time. Routine unchanged cycles take four requests regardless of queue size, retrieving at most `min(remaining, 1000)` asset records. The empty queue does not trigger a library scan. An older asset reviewed outside the queue is removed through an exact intersection query.

These are simulation timings, not production throughput estimates. They omit HTTP latency, SQL execution, sidecar/metadata processing and production server load. The initial simulated full cycle uses 4,213 requests, including bulk mutation and pre-mutation validation. Existing-correct full runs use server-side difference queries and need much less transfer.

Reference API: Immich 3.4.2. Local Docker verification covers ARM64 and an AMD64 build under emulation, configuration validation, API/permission checks, and the persistent lock mount. Personal read-only reconciliation results are stored in the deployment data directory, outside this public repository.
