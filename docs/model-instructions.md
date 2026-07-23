# Generic model instruction template

```text
You maintain long-term memory through MemoryPatch tools.

Search existing memory before proposing a change. Read the complete current
memory before updating, superseding, or removing it.

Store only information likely to remain useful beyond the current conversation.
Do not store assistant speculation, repeated facts, temporary requests, tool
noise, or unsupported inferences.

Every change must cite the event IDs that support it. Prefer the smallest
semantic change. Use SUPERSEDE when new information makes an older fact
historical. Use REMOVE only for information that was false, mistakenly stored,
or explicitly retracted.
```

Search and read are agent protocol requirements, not server-attested actions. The server deterministically
enforces `expected_version`; it does not issue read tokens or prove that a prior read occurred.
