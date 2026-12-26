# Universal model routing v2

The v2 bridge routes candidate work across text, vision, ASR, OCR, TTS, embedding
and image generation. It has its own command entry point. Existing v1 commands
retain their receipt and approval contracts.

| Preset | Host agent | Online API |
| --- | --- | --- |
| antigravity, codex | text, vision, ocr, image_gen | asr, tts, embedding |
| claude_code, cursor | text, vision, ocr | asr, tts, embedding, image_gen |
| headless_online | | all seven |
| strict_local | | |

Strict-local mode delegates all seven capabilities to the local caller.
Sensitive inputs also resolve locally by default. Use
`--allow-cloud-override` only for an explicitly approved sensitive request.
`--strict-local` takes precedence. Example task aliases: research_query → text, claim_assist → text, controlled_summary → text, visual_claim_assist → vision, embedding_candidate → embedding.

## Check routes

```console
python -m research_workflow.universal_gateway_bridge route --standalone --host-runtime codex
python -m research_workflow.universal_gateway_bridge route research_query --privacy-tier sensitive
```

When MPG is installed, its configured slots and OS keyring are used by default.
Specify `--host-runtime` to apply a preset for this call. MPG handles onboarding
and reuse of one stored key per provider across compatible capabilities in its
23-provider catalog. Enable online execution explicitly with `--authorized`
and a positive `--max-cost-usd` within the configured slot limit. Use a shared
`--ledger-path` across output directories for a common execution budget and
`--request-id` to bind retries to the original request. Standalone settings
are selected when MPG is absent or `--standalone` is supplied. An incompatible
installed gateway returns an error. Use an environment with v2 MPG when running
the shared mode. A public v2 reference build can be installed with:

```console
python -m pip install "model-provider-gateway @ git+https://github.com/lightcoloror/model-provider-gateway-oss.git@ec75a103dd595b7e1584c2584a4b3067476bbf8f"
```

Standalone routing reads only the presence of capability-matched provider keys,
such as `OPENAI_API_KEY`, `MISTRAL_API_KEY`, and `ASSEMBLYAI_API_KEY`. A
standalone online route with explicit authorization returns `delegate_online`
and the eligible provider IDs. The caller selects and invokes its independent
adapter and enforces the budget. Local routing returns `delegate_local`.
These statuses describe delegation. There is no automatic provider fallback or
retry.

## Complete a host handoff

```console
python -m research_workflow.universal_gateway_bridge execute research_query --host-runtime codex --instruction-file prompt.txt --output-dir run
python -m research_workflow.universal_gateway_bridge submit PACKET_PATH --packet-sha256 ORIGINAL_DIGEST --result-json result.json --output-dir run/submission
```

Use a separate output directory for each host request. Exit code 11 means the
caller must fulfill the instruction and submit its candidate output. Read
`packet_path` and `packet_sha256` from the standalone receipt or the MPG
receipt's `metadata`. Retain the original digest from that receipt.
For file outputs, pass one or more `--output-file` arguments. Submission verifies
the packet digest, expiry and original input files. A successful submission
produces a candidate artifact for the caller to review. Keep instructions and
outputs free of credentials. Exit code 2 indicates a blocked or unconfigured
request. An all-slot `route` command returns a report with a status per slot.
