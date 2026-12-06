# Agent evaluation and verification

Use a small synthetic dataset with deterministic criteria. Observe tool execution through a wrapper around the real registry rather than trusting model text to describe tool outcomes. Compare arguments, call IDs, batch relationships, results and failure classifications. Check normalized numeric answers and UTC instants instead of verbatim wording. The same scorer supports a scripted infrastructure run and a separately gated live model sample. Known input and output token counts and unreported attempt counts are presented independently.

An LLM judge would introduce cost and nondeterministic grading. A dedicated evaluation framework would add a dependency for a small fixed dataset. The local harness uses the existing LLM service, graph and tools and prints summaries containing synthetic case IDs and bounded metrics. The dataset is a regression baseline and makes no general claim about model quality or production capacity.

Process-level checkpoint verification kills only the test subprocess and uses a disposable PostgreSQL database. It covers a committed boundary and a committed in-flight marker in separate cases. The test explicitly advances the lease and starts a fresh process. Separate tests exercise stale fencing tokens, cleanup under a row lock, and provider/tool calls without a checked-out connection.

Resume admission occurs before acquiring the durable claim. A rate rejection leaves a new run's deadline unset. Accepted resumes share the original process admission and use the earlier of the original persisted deadline and the current admission deadline.
