# Week 1 agent

The page shows the rates, the 15-bar chart, and the filtered table before Show me. Talk to the agent sits under that chart.

Python builds the context: national rate, counts, the chart axis titles, each bar's name, rate, and gap, and the table rows after the State code and Name contains filters. Before Show me, and before a typed answer that names the furthest-behind place or its gap, that one bar is left out of the context. After Show me, the context includes it.

When `GROQ_API_KEY` is set and `LLM_BACKEND` is unset, the hosted model answers the question from that context. Python checks every number against the context and rejects a reply that names the hidden place. When the key is absent, Python answers from the same figures and the caption says a hosted model is not configured. The key is never written into the repository or the reply.

The owner sign-in is not on the page. Visit caps and the seed-record refusal still apply. Nothing on the page checks an owner flag.
