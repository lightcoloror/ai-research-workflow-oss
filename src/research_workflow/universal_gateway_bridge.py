"""Opt-in universal model routing and candidate-only host handoff."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from datetime import UTC, datetime, timedelta
from functools import partial
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

CONSUMER_ID = "ai_research_workflow"
TASK_CAPABILITIES = {
    "research_query": "text",
    "claim_assist": "text",
    "controlled_summary": "text",
    "visual_claim_assist": "vision",
    "embedding_candidate": "embedding",
}
CAPABILITIES = ("text", "vision", "asr", "ocr", "tts", "embedding", "image_gen")
HOST_PRESETS = ("antigravity", "codex", "claude_code", "cursor", "headless_online", "strict_local")
EXIT_AWAITING_HOST_AGENT = 11

# Capability-specific choices for independent adapters. Environment values stay in process.
PROVIDER_ENV = {
    "openai": ("OPENAI_API_KEY", ("text", "vision", "asr", "tts", "embedding", "image_gen")),
    "gemini": ("GEMINI_API_KEY", ("text", "vision", "embedding")),
    "anthropic": ("ANTHROPIC_API_KEY", ("text", "vision")),
    "deepseek": ("DEEPSEEK_API_KEY", ("text",)),
    "mistral": ("MISTRAL_API_KEY", ("text", "vision", "ocr", "embedding")),
    "assemblyai": ("ASSEMBLYAI_API_KEY", ("asr",)),
    "siliconflow": ("SILICONFLOW_API_KEY", ("embedding",)),
    "dashscope": ("DASHSCOPE_API_KEY", CAPABILITIES),
}


def _gateway(standalone):
    if standalone:
        return None
    try:
        import_module("model_provider_gateway")
    except ModuleNotFoundError as exc:
        if exc.name != "model_provider_gateway":
            raise
        return None
    # An installed but incompatible MPG must fail closed.
    return partial(import_module, package="model_provider_gateway")


def _routing_options(task, host_runtime, privacy_tier, strict_local, allow_cloud_override, gateway):
    capability = TASK_CAPABILITIES.get(task, task)
    if capability not in CAPABILITIES:
        raise ValueError(f"unsupported capability or task: {task}")
    if host_runtime is not None and host_runtime not in HOST_PRESETS:
        raise ValueError(f"unsupported host preset: {host_runtime}")
    if privacy_tier not in ("public", "synthetic", "sensitive"):
        raise ValueError(f"unsupported privacy tier: {privacy_tier}")
    force_local = (
        strict_local or host_runtime == "strict_local"
        or (privacy_tier == "sensitive" and not allow_cloud_override)
    )
    mode = "local" if force_local else None
    if not force_local and gateway and host_runtime:
        mode = gateway(".capability_router").HOST_AGENT_PRESETS[host_runtime]["slot_modes"][capability]
    return capability, {
        "privacy_tier": privacy_tier,
        "strict_local": force_local,
        "allow_cloud_override": allow_cloud_override,
        "host_agent_available": host_runtime != "headless_online",
        "override_mode": mode,
    }


def _standalone_route(capability, preset, force_local):
    host_caps = {"text", "vision", "ocr"}
    if preset in ("antigravity", "codex"):
        host_caps.add("image_gen")
    mode = "online_api"
    if force_local:
        mode = "local"
    elif preset != "headless_online" and capability in host_caps:
        mode = "host_agent"
    providers = []
    if mode == "online_api":
        providers = [
            provider for provider, (env, caps) in PROVIDER_ENV.items()
            if capability in caps and os.environ.get(env, "").strip()
        ]
    ready = mode != "online_api" or bool(providers)
    return {
        "capability": capability,
        "host_agent_preset": preset,
        "effective_mode": mode,
        "dispatch_target": mode if ready else None,
        "status": "ready" if ready else "needs_configuration",
        "reason": None if ready else "credential_missing",
        "exit_code": (EXIT_AWAITING_HOST_AGENT if mode == "host_agent" else 0) if ready else 2,
        "available_env_providers": providers,
        "automatic_fallback_allowed": False,
    }


def resolve_capability(
    task, *, state_dir=None, host_runtime=None, privacy_tier="public", strict_local=False,
    allow_cloud_override=False, standalone=False, secret_store=None,
):
    """Resolve one capability without network calls or exposing credentials."""
    gateway = _gateway(standalone)
    capability, options = _routing_options(
        task, host_runtime, privacy_tier, strict_local, allow_cloud_override, gateway,
    )
    if gateway is None:
        decision = _standalone_route(capability, host_runtime or "antigravity", options["strict_local"])
    else:
        decision = gateway(".capability_router").resolve_capability_route(
            capability, state_dir=state_dir, secret_store=secret_store, **options,
        )
        # The MPG decision can contain the full internal profile. Expose only route metadata.
        fields = (
            "capability", "host_agent_preset", "effective_mode", "dispatch_target", "status",
            "reason", "exit_code", "provider_id", "preset_id", "local_adapter_id",
            "routing_revision", "automatic_fallback_allowed",
        )
        decision = {key: decision.get(key) for key in fields}
        if host_runtime:
            decision["host_agent_preset"] = host_runtime
    return {"backend": "standalone" if gateway is None else "model_provider_gateway", **decision}


def _digest(payload):
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _artifact(path):
    path = Path(path).expanduser().resolve(strict=True)
    with path.open("rb") as handle:
        return {"path": str(path), "sha256": hashlib.file_digest(handle, "sha256").hexdigest()}


def _write_json(path, payload):
    content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(content.encode("utf-8"))
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def execute_capability(
    task, *, instruction, output_dir, artifacts=(), state_dir=None, host_runtime=None,
    privacy_tier="public", strict_local=False, allow_cloud_override=False, standalone=False,
    authorized=False, max_cost_usd=0.0, secret_store=None, transport=None, ledger_path=None,
    request_id=None,
):
    """Execute via MPG, or dispatch to an independent local, host or provider adapter."""
    if not instruction.strip():
        raise ValueError("instruction must not be empty")
    if not math.isfinite(max_cost_usd) or max_cost_usd < 0:
        raise ValueError("max_cost_usd must be finite and nonnegative")
    gateway = _gateway(standalone)
    capability, options = _routing_options(
        task, host_runtime, privacy_tier, strict_local, allow_cloud_override, gateway,
    )
    if gateway is not None:
        result = gateway(".multimodal_execution").execute_capability_via_router(
            capability=capability, consumer_id=CONSUMER_ID, task=task, instruction=instruction,
            artifacts=artifacts, output_dir=output_dir, state_dir=state_dir, secret_store=secret_store,
            authorized=authorized, max_cost_usd=max_cost_usd, transport=transport, ledger_path=ledger_path,
            request_id=request_id, **options,
        )
        return {**result, "backend": "model_provider_gateway", "candidate_only": True}

    route = _standalone_route(capability, host_runtime or "antigravity", options["strict_local"])
    target = route["dispatch_target"]
    if target == "online_api" and (not authorized or max_cost_usd == 0):
        return {
            **route, "backend": "standalone", "status": "blocked", "exit_code": 2,
            "reason": "authorization_and_cost_ceiling_required", "candidate_only": True,
        }
    if target != "host_agent":
        status = {"local": "delegate_local", "online_api": "delegate_online"}.get(target, route["status"])
        return {**route, "backend": "standalone", "status": status, "candidate_only": True}

    packet_id = uuid4().hex
    packet = {
        "schema": f"{CONSUMER_ID}.standalone_handoff.v2",
        "handoff_id": packet_id,
        "task": task,
        "capability": capability,
        "privacy_tier": privacy_tier,
        "cloud_override_approved": privacy_tier == "sensitive" and allow_cloud_override,
        "instruction": instruction,
        "artifacts": [_artifact(path) for path in artifacts],
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }
    checksum = _digest(packet)
    path = Path(output_dir).expanduser().resolve() / f"host-handoff-{packet_id}.json"
    _write_json(path, {**packet, "packet_sha256": checksum})
    return {
        **route, "backend": "standalone", "status": "awaiting_host_agent", "candidate_only": True,
        "handoff_id": packet_id, "packet_path": str(path), "packet_sha256": checksum,
    }


def submit_host_result(packet_path, *, packet_sha256, output_dir, result_data=None, output_files=()):
    """Bind a candidate result to the original receipt and unchanged inputs."""
    packet_bytes = Path(packet_path).read_bytes()
    packet = json.loads(packet_bytes)
    stored_digest = packet.pop("packet_sha256")
    if stored_digest != packet_sha256 or _digest(packet) != packet_sha256:
        raise ValueError("handoff packet digest mismatch")
    output_files = tuple(output_files)
    if result_data is None and not output_files:
        raise ValueError("host submission requires result data or output files")
    if packet["schema"] == "model_provider_gateway.host_handoff_packet.v1":
        if packet["consumer_id"] != CONSUMER_ID:
            raise ValueError("handoff packet belongs to a different consumer")
        gateway = _gateway(False)
        if gateway is None:
            raise ValueError("MPG is required to submit an MPG handoff")
        with TemporaryDirectory() as snapshot_dir:
            snapshot = Path(snapshot_dir) / "host-handoff-packet.json"
            snapshot.write_bytes(packet_bytes)
            result = gateway(".host_handoff").submit_host_handoff(
                packet_path=snapshot, output_dir=output_dir, result_data=result_data, output_files=output_files,
            )
        return {**result, "exit_code": 0, "candidate_only": True}
    if packet["schema"] != f"{CONSUMER_ID}.standalone_handoff.v2":
        raise ValueError("unexpected handoff schema")
    if datetime.fromisoformat(packet["expires_at"]) <= datetime.now(UTC):
        raise ValueError("handoff packet expired")
    if any(_artifact(item["path"]) != item for item in packet["artifacts"]):
        raise ValueError("handoff input artifact changed")
    submission = {
        "schema": f"{CONSUMER_ID}.standalone_submission.v2",
        "handoff_id": packet["handoff_id"], "packet_sha256": packet_sha256,
        "task": packet["task"], "capability": packet["capability"],
        "status": "completed", "exit_code": 0, "candidate_only": True,
        "result_data": result_data, "output_artifacts": [_artifact(path) for path in output_files],
    }
    path = Path(output_dir).expanduser().resolve() / f"host-submission-{uuid4().hex}.json"
    _write_json(path, {**submission, "submission_sha256": _digest(submission)})
    return {**submission, "submission_path": str(path)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    route = commands.add_parser("route", help="show one route or all seven")
    route.add_argument("task", nargs="?")
    execute = commands.add_parser("execute")
    execute.add_argument("task")
    execute.add_argument("--instruction-file", required=True, type=Path)
    execute.add_argument("--output-dir", required=True, type=Path)
    execute.add_argument("--artifact", action="append", default=[])
    execute.add_argument("--authorized", action="store_true")
    execute.add_argument("--max-cost-usd", type=float, default=0.0)
    execute.add_argument("--ledger-path", type=Path)
    execute.add_argument("--request-id")
    for command in (route, execute):
        command.add_argument("--standalone", action="store_true")
        command.add_argument("--state-dir", type=Path)
        command.add_argument("--host-runtime", choices=HOST_PRESETS)
        command.add_argument("--privacy-tier", choices=("public", "synthetic", "sensitive"), default="public")
        command.add_argument("--strict-local", action="store_true")
        command.add_argument("--allow-cloud-override", action="store_true")
    submit = commands.add_parser("submit")
    submit.add_argument("packet_path", type=Path)
    submit.add_argument("--packet-sha256", required=True)
    submit.add_argument("--output-dir", required=True, type=Path)
    submit.add_argument("--result-json", type=Path)
    submit.add_argument("--output-file", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        if args.command == "submit":
            result = submit_host_result(
                args.packet_path, packet_sha256=args.packet_sha256, output_dir=args.output_dir,
                result_data=json.loads(args.result_json.read_text(encoding="utf-8")) if args.result_json else None,
                output_files=args.output_file,
            )
        else:
            options = {
                key: getattr(args, key) for key in (
                    "standalone", "state_dir", "host_runtime", "privacy_tier", "strict_local", "allow_cloud_override",
                )
            }
            if args.command == "execute":
                result = execute_capability(
                    args.task, instruction=args.instruction_file.read_text(encoding="utf-8"),
                    artifacts=args.artifact, output_dir=args.output_dir, authorized=args.authorized,
                    max_cost_usd=args.max_cost_usd, ledger_path=args.ledger_path,
                    request_id=args.request_id, **options,
                )
            elif args.task:
                result = resolve_capability(args.task, **options)
            else:
                result = {"capabilities": {cap: resolve_capability(cap, **options) for cap in CAPABILITIES}}
    except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.exit(2, f"Universal routing failed ({type(exc).__name__}). Check the gateway version and inputs.\n")
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return result.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
