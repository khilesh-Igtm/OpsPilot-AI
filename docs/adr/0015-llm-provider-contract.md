# Provider-independent LLM execution

Phase 2.2 moves the Phase 2.1 generation types and execution policy into a provider-independent core. `LLMProvider` is a structural async protocol for one text generation attempt. It accepts a typed prompt and returns visible text, a normalized finish reason, and optional token usage. Gemini's adapter is the only production implementation and is the boundary for Google SDK objects.

The FastAPI route depends on `LLMService`. It checks the session, Origin, and CSRF proof, reads the bounded body, and supplies the authenticated account ID. The database identity check completes before inference. The service depends on the protocol and an immutable policy, so it needs no provider or deployment settings. It owns account and process admission, the concurrency slot, deadline, and jittered retry loop. A cancellation propagates to the caller and releases the slot, including during retry backoff. Provider-side work may already have begun.

The application lifespan selects Gemini through the validated `OPSPILOT_LLM_PROVIDER` setting. It translates the existing Gemini settings into the execution policy once and owns the SDK context and shutdown. A blank key leaves the service disabled. The fake is an explicit dependency in tests. The smoke command uses the same composition.

Adapters normalize known provider failures before returning to the service. Only the explicit transient category permits a retry. Quota, credential, model, safety, empty, malformed, ambiguous, and unexpected failures end the attempt. The route maps those categories to the established Phase 2.1 status codes, public error codes, and messages. It keeps local `Retry-After` and no-store behavior. Provider exceptions and payloads stay out of logs and error responses.

A callable would be smaller but would leave the attempt semantics implicit. An abstract base class or mutable provider registry would introduce inheritance or registration rules for a single production adapter. Structural typing lets tests substitute a scripted provider without importing the SDK in service tests. The limiter still applies per process, and only one text provider is configured at a time.

If tool proposals are added later, give them a separate typed request and result contract. Keep selection, argument validation, resource ownership, approval and dispatch policy in deterministic code. Provider output never grants permission to execute a tool.
