# Bounded Gemini text generation

Phase 2.1 introduces one authenticated text endpoint at `/api/v1/llm/generate` and an SDK adapter. It precedes the execution and persistence steps in the architecture roadmap.

The app lifespan opens one reusable Gemini Developer API SDK client per process when the key and model are set. FastAPI checks the live session, exact Origin, and CSRF proof before reading the bounded request body. The database identity check closes before inference. A typed service admits the request using a rolling process and per-account rate limit, holds one concurrency slot through retries, and releases it on failure, timeout, or cancellation. The process-wide rate cap also bounds the size of the in-memory admission history.

The adapter asks the configured model for one candidate, sends the output budget, and disables automatic function calling. It normalizes visible text, drops thought parts, and returns only finish reason and available numeric token metadata alongside the text. Model output carries no authorization. FastAPI returns private responses with a stable, sanitized failure code. The endpoint adds no browser proxy in this phase. Future browser exposure should use a single explicit same-origin route.

The SDK uses one transport attempt. The service applies a capped exponential backoff with full jitter for connect failures and selected upstream 5xx responses. The overall deadline bounds the whole sequence. Quota, credentials, blocked results, ambiguous read/write failures and invalid responses end the request without automatic retry. A provider can still charge for a call it accepted, including one that timed out or returned a retried 5xx.

Direct REST would avoid SDK dependencies but require maintaining the provider wire schema. SDK-only retry would be shorter to configure but would put this service's selective retry policy at the transport layer. A distributed limiter would coordinate across workers at the cost of infrastructure or building persistent quota state. The process-local limiter fits this milestone and should be paired with provider project quotas across replicas. FastAPI remains the authority for sessions and access.
