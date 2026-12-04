---
name: agentic-engineering
description: Design or change the DuCO-Agent LangGraph agent - typed state, nodes, tool calling, dynamic/conditional routing, checkpointing, bounded retries, reflection and repair loops, human-review interrupts and execution traces. Use when adding or modifying graph nodes, edges, agent tools, routing logic or agent state, or when asked whether the system is "really agentic".
---

# Agentic Engineering (LangGraph)

Agentic autonomy is 40% of the grade. The graph must make **state-dependent decisions**;
a fixed sequence of LLM calls dressed up as an agent is rejected.

## Trigger conditions
- Creating/modifying anything under the orchestration layer (graph, nodes, state, tools).
- Adding a new capability the agent must decide when to use.
- Debugging routing, loops, retries or stuck runs.

## Required inputs
- The capability or change requested and the assessment criterion it serves.
- Current state schema and graph topology (read the graph module, not the whole repo).
- Which domain services the agent will call as tools (they must already be deterministic).

## Procedure
1. **State first.** Define/extend a typed state (`TypedDict` or Pydantic) with explicit
   fields: inputs, extracted entities (+confidence, evidence), validation findings,
   adjudication result, `attempts` per node, `route_reason`, `review_required`, `trace`.
   Use reducers (e.g. `Annotated[list, operator.add]`) for append-only fields.
2. **Nodes do one thing.** Each node reads state, calls at most one capability (LLM call,
   tool, or deterministic service) and returns a partial state update. No hidden globals.
3. **LLM reasons, tools compute.** LLM nodes plan, classify, choose tools and draft text via
   structured output. All money flows through deterministic domain tools; the LLM never
   produces a final financial figure.
4. **Dynamic routing.** Use `add_conditional_edges` with router functions that depend on
   state: document type, confidence thresholds, validation errors, missing evidence,
   policy count, scenario type. Each route decision appends `route_reason` to the trace.
5. **Tool calling.** Expose domain services as typed tools (Pydantic args). The model may
   choose among them (e.g. simulate scenario, look up code, request more evidence).
   Validate tool arguments before execution; reject unknown tools.
6. **Reflection and repair.** After extraction/adjudication, a critic node checks
   invariants and cross-field consistency (line items sum to total, dates, currency).
   On failure route to a repair node with the specific error; bound loops with
   `attempts[node] < MAX_ATTEMPTS` (default 2-3) and a graph `recursion_limit`.
7. **Human review.** Low confidence, inferred clinical codes, invariant failures after
   max repairs, or injection signals route to a `human_review` node using `interrupt()`;
   resuming continues from the checkpoint with reviewer input.
8. **Checkpointing.** Compile with a checkpointer (in-memory for tests, SQLite for demo)
   and a `thread_id` per case so runs are resumable and replayable.
9. **Observability.** Append structured trace events per node: node, inputs hash,
   decision, tool calls, duration, outcome, retry count. Redact PHI. Optionally export to
   LangSmith only when explicitly configured; offline by default.
10. **Offline mode.** Provide a deterministic stub model so the full graph runs without
    API keys for tests and the demo.

## Validation criteria
- At least two materially different inputs take different graph paths, shown by a routing
  evaluation test asserting the visited node sequence.
- Retry and repair loops terminate (test the max-attempt path).
- Human-review path is reachable and resumable from a checkpoint.
- No monetary value in the final result originates from LLM text.
- Graph renders (`graph.get_graph().draw_mermaid()`) and matches `docs/ARCHITECTURE.md`.

## Expected outputs
- Updated state schema, nodes, routers and tool definitions with type hints.
- Routing/recovery tests in `tests/integration/` using the stub model.
- Mermaid diagram and node table updated in `docs/ARCHITECTURE.md`; decision in
  `docs/DECISIONS.md` if topology changed.

## Anti-patterns (reject)
- `chain = prompt1 | llm | prompt2 | llm` presented as an agent.
- Routers that ignore state or always return the same edge.
- Unbounded `while` loops, retries without limits, or silent exception swallowing.
- LLM computing deductibles, coinsurance or payer splits.
