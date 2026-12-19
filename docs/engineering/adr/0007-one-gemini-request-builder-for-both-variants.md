# ADR 0007: One private Gemini request builder, with Vertex-only fields omitted

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** repository owner

## Context

`GeminiAPILLMService` subclasses `VertexGeminiLLMService` and built a Vertex request, then removed `labels` and `cached_content`. The rest of the mapping is the same.

## Options considered

A) Leave the build-and-strip. B) Split the public class hierarchy. C) One private function, `variant="vertex"|"api"`, called from both existing `_build_request` hooks after each instance resolves `_param` and `_effort`.

## Decision

C. The public inheritance chain stays, so class identity and overrides stay as they are. Vertex-only keys are not put on the Developer API request.

## Consequences

A later Gemini divergence can still be a separate change. This does not change auth, quota, clients, or the E2A pin. No consumer has to upgrade for this.
