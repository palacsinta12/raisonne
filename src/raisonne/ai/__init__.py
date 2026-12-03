"""AI jobs over the catalog (SPEC: M7 AI triage), run through the Claude Message Batches API.

    python -m raisonne ai triage   [--pilot N] [--images] [--model M] [--submit]
    python -m raisonne ai describe [--pilot N] [--model M] [--submit]
    python -m raisonne ai status
    python -m raisonne ai collect BATCH_ID
    python -m raisonne ai collect '*'     # every ended batch not yet collected (or: all)

Without --submit a job is a dry run: it builds the requests, saves them under data/ai/, and prints
the number of requests and an estimated cost; nothing is sent and nothing is spent. Results come
back as findings (source llm) in data/ai/findings_*.json, which `apply-findings` applies and flags.
"""
