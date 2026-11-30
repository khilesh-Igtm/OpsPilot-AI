# Agent orchestration

Status: proposed

## Decision
LangGraph with durable checkpoints and typed adapters.

## Alternatives
Direct model calls or custom state machine could be simpler for single-step flows.

## Consequences
Framework dependency is justified by resumable multi-step workflows; test restart and replay.
