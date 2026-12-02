# Week 1 agent

The page shows the rates, the 15-bar chart, and the filtered table before Show me. Talk to the agent sits under that chart.

Python builds the context: national rate, counts, the chart axis titles, each bar's name, rate, and gap, and the table rows after the State code and Name contains filters. Before Show me, and before a typed answer that names the furthest-behind place or its gap, that one bar is left out of the context. After Show me, the context includes it.

When `GROQ_API_KEY` is set and `LLM_BACKEND` is unset, the hosted model answers the question from that context. The call uses `qwen/qwen3.8-27b` with `reasoning_effort` set to `none`, `max_completion_tokens` 500, and a 30 second timeout. The prompt is the question plus the 15 chart bars (name, rate, gap), the national rate, the counts, and the hidden-bar rule. It is kept at or under 1800 estimated input tokens. A 413 or 429 is not retried. The caption says the hosted model was busy. Other failures retry once on a timeout, an empty reply, or HTTP 5xx. Python checks every number against the context and rejects a reply that names the hidden place. If the call fails, the caption names the exception class or HTTP status and the page answers from the figures. When the key is absent, the caption says a hosted model is not configured. The key is never written into the repository or the reply.

The owner sign-in is not on the page. Visit caps and the seed-record refusal still apply. Nothing on the page checks an owner flag.
