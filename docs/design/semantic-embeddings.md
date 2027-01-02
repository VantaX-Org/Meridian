# Semantic embeddings for the NXT Meridian matcher: design note

Status: proposal only. No model, dependency or schema change is included in this branch. A decision is needed from the user (end of this note).

## Today

`ai_semantic_matcher.py` prompts an LLM with value shapes. It does not compare meaning numerically, so it cannot rank candidates cheaply, cannot run over millions of values, and gives no stable score. NXT Meridian must stay on-prem and the LLM sees aggregates only, so any embedding must be computed locally and the vectors must never leave the tenant database.

## Proposal

Embed short text (field labels, descriptions, material and customer descriptions, value shapes) with a local multilingual encoder. Store vectors in PostgreSQL with pgvector, tenant-scoped under the same RLS as the source table. Retrieve nearest neighbours, then keep the existing deterministic rules as the final decision; the vector score is one input to the existing confidence calculation, never the sole basis for an automatic change.

## Footprint options (approximate; measure on the Komatsu hardware before committing)

| Option | Model size on disk | RAM at runtime | Dim | Notes |
|---|---|---|---|---|
| Small multilingual (MiniLM-class, 118M) | about 0.45 GB | about 1 GB | 384 | CPU is adequate; hundreds of short strings per second per core batched |
| Base multilingual (e5/bge-base class, about 280M) | about 1.1 GB | about 2 GB | 768 | Better on mixed English/Afrikaans/Portuguese text; CPU workable for batch jobs |
| Large multilingual (about 560M) | about 2.2 GB | about 4 GB | 1024 | Best recall; wants a GPU for interactive use, CPU only for overnight batch |

Runtime needs one inference library (ONNX Runtime or sentence-transformers with torch). Torch is a large new dependency (several GB in the image); ONNX Runtime is much smaller. Either is a new heavy dependency and is why this branch does not add it.

Index size: vectors are 4 bytes per dimension. One million values at 384 dims is about 1.5 GB raw, at 768 about 3 GB, before the HNSW index overhead (roughly 1.5 to 2 times). Embed distinct values and shapes, not every row, which cuts this by one to two orders of magnitude on master data.

## What stays on-prem

Model weights are copied in once from an approved source and checksummed; no inference call leaves the host. Vectors and source text stay in the tenant database. The LLM continues to see aggregates only.

## Risks

- Licence review of the chosen model weights.
- Model version changes alter vectors; store the model id and re-embed on change.
- SAP codes and part numbers embed poorly; keep exact and fuzzy matching for those and use embeddings only for descriptive text.
- Cost of a GPU if interactive latency is required.

## Decision needed from the user

1. Approve adding one inference runtime (ONNX Runtime preferred) and one model, and which size (small, base or large).
2. Confirm pgvector may be installed on the production PostgreSQL.
3. Confirm the first use case (suggested: duplicate and near-duplicate material and customer descriptions, then field mapping suggestions).
4. Confirm CPU-only is acceptable for the first release.
