from __future__ import annotations

import json

import pytest

from research_workflow import universal_gateway_bridge as bridge


@pytest.mark.parametrize("preset", bridge.HOST_PRESETS)
def test_standalone_presets_cover_all_slots(monkeypatch, preset):
    for env, _ in bridge.PROVIDER_ENV.values():
        monkeypatch.delenv(env, raising=False)
    results = {
        cap: bridge.resolve_capability(cap, host_runtime=preset, standalone=True)
        for cap in bridge.CAPABILITIES
    }
    expected_host = set()
    if preset in ("codex", "antigravity", "cursor", "claude_code"):
        expected_host = {"text", "vision", "ocr"}
    if preset in ("codex", "antigravity"):
        expected_host.add("image_gen")
    for cap, row in results.items():
        assert row["backend"] == "standalone"
        assert row["automatic_fallback_allowed"] is False
        if preset == "strict_local":
            assert (row["dispatch_target"], row["exit_code"]) == ("local", 0)
        elif cap in expected_host:
            assert (row["dispatch_target"], row["exit_code"]) == ("host_agent", 11)
        else:
            assert (row["dispatch_target"], row["exit_code"]) == (None, 2)


def test_standalone_reads_only_capability_matched_env(monkeypatch, tmp_path):
    for env, _ in bridge.PROVIDER_ENV.values():
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-provider-value")
    options = {"standalone": True, "host_runtime": "headless_online"}
    assert bridge.resolve_capability("ocr", **options)["exit_code"] == 2
    route = bridge.resolve_capability("tts", **options)
    assert route["available_env_providers"] == ["openai"]
    assert "synthetic-provider-value" not in json.dumps(route)
    execution = {"instruction": "Synthetic input", "output_dir": tmp_path}
    assert bridge.execute_capability("tts", **execution, **options)["exit_code"] == 2
    receipt = bridge.execute_capability(
        "tts", authorized=True, max_cost_usd=0.01, **execution, **options,
    )
    assert receipt["status"] == "delegate_online"


@pytest.mark.parametrize("standalone", [True, False])
def test_sensitive_default_and_explicit_opt_in(standalone, tmp_path):
    if not standalone:
        pytest.importorskip("model_provider_gateway.capability_router")
    options = {
        "standalone": standalone, "state_dir": tmp_path, "privacy_tier": "sensitive",
        "host_runtime": "codex",
    }
    assert bridge.resolve_capability("vision", **options)["dispatch_target"] == "local"
    assert bridge.resolve_capability("vision", allow_cloud_override=True, **options)["exit_code"] == 11
    result = bridge.resolve_capability("vision", strict_local=True, allow_cloud_override=True, **options)
    assert result["dispatch_target"] == "local"


@pytest.mark.parametrize("standalone", [True, False])
def test_cli_handoff_and_submission(standalone, tmp_path, capsys):
    if not standalone:
        pytest.importorskip("model_provider_gateway.multimodal_execution")
    instruction = tmp_path / "instruction.txt"
    instruction.write_text("Review the synthetic artifact.", encoding="utf-8")
    artifact = tmp_path / "attachment.txt"
    artifact.write_text("Original synthetic input.", encoding="utf-8")
    task = next(iter(bridge.TASK_CAPABILITIES))
    args = [
        "execute", task, "--instruction-file", str(instruction), "--output-dir", str(tmp_path / "run"),
        "--state-dir", str(tmp_path / "state"), "--artifact", str(artifact), "--host-runtime", "codex",
    ]
    if standalone:
        args.append("--standalone")
    assert bridge.main(args) == 11
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "awaiting_host_agent"
    handoff = result if standalone else result["metadata"]
    submission = {
        "packet_path": handoff["packet_path"], "packet_sha256": handoff["packet_sha256"],
        "output_dir": tmp_path / "submitted", "result_data": {"review": "synthetic response"},
    }
    assert bridge.submit_host_result(**submission)["candidate_only"] is True
    artifact.write_text("Modified synthetic input.", encoding="utf-8")
    with pytest.raises(ValueError, match="artifact"):
        bridge.submit_host_result(**submission)
    with pytest.raises(ValueError, match="digest"):
        bridge.submit_host_result(**{**submission, "packet_sha256": "0" * 64})


def test_package_absent_falls_back_but_broken_install_fails_closed(monkeypatch):
    def missing_package(name, **_):
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(bridge, "import_module", missing_package)
    assert bridge.resolve_capability("text")["backend"] == "standalone"

    def incomplete_install(name, **_):
        if name.startswith("."):
            raise ModuleNotFoundError(name=f"model_provider_gateway{name}")
        return object()

    monkeypatch.setattr(bridge, "import_module", incomplete_install)
    with pytest.raises(ModuleNotFoundError):
        bridge.resolve_capability("text")


def test_mpg_routes_all_slots_and_reuses_one_provider_key(tmp_path, monkeypatch):
    router = pytest.importorskip("model_provider_gateway.capability_router")
    catalog = pytest.importorskip("model_provider_gateway.universal_catalog")
    secrets = pytest.importorskip("model_provider_gateway.secrets")
    value = "synthetic-shared-provider-value"

    class MemoryStore:
        def __init__(self):
            self.values = {}

        def get(self, name):
            return self.values.get(name)

        def set(self, name, secret):
            self.values[name] = secret

    store = MemoryStore()
    monkeypatch.setattr(router, "_default_secret_store", lambda: store)
    monkeypatch.setattr(secrets, "KeyringSecretStore", lambda: store)
    options = {"state_dir": tmp_path / "state", "host_runtime": "codex"}
    assert len(catalog.universal_provider_ids()) >= 23
    for capability in bridge.CAPABILITIES:
        assert bridge.resolve_capability(capability, **options)["backend"] == "model_provider_gateway"

    service = catalog.UniversalOnboardingService(catalog.UniversalProfileStore(options["state_dir"]), store)
    presets = {
        "text": ("openai", "openai-gpt-5-6-luna"),
        "vision": ("openai", "openai-gpt-5-6-luna"),
        "asr": ("assemblyai", "assemblyai-universal-2"),
        "ocr": ("mistral", "mistral-ocr-4-0"),
        "tts": ("openai", "openai-gpt-4o-mini-tts"),
        "embedding": ("siliconflow", "siliconflow-bge-m3"),
        "image_gen": ("openai", "openai-gpt-image-1"),
    }
    slots = router.CapabilityRoutingStore(options["state_dir"])
    for capability, (provider, preset) in presets.items():
        service.onboard_provider(provider, preset_id=preset, api_key=value)
        slots.bind_slot(
            capability, mode="online_api", provider_id=provider, preset_id=preset,
            max_cost_usd_per_call=1.0, daily_budget_usd=5.0,
        )
    assert len(store.values) == len({provider for provider, _ in presets.values()})

    calls = []

    class Transport:
        def execute(self, *, capability, secret, **_):
            assert secret == value
            calls.append(capability)
            return {"output_text": "synthetic output", "estimated_cost_usd": 0.01}

    options.update(
        host_runtime="headless_online", instruction="Synthetic input", max_cost_usd=0.25,
        transport=Transport(),
    )
    result = bridge.execute_capability("text", output_dir=tmp_path / "unauthorized", **options)
    assert result["error_class"] == "authorization_required"
    assert calls == []
    for capability in bridge.CAPABILITIES:
        result = bridge.execute_capability(
            capability, authorized=True, output_dir=tmp_path / capability, **options,
        )
        assert result["exit_code"] == 0
        assert result["candidate_only"] is True
        assert value not in json.dumps(result)
    assert calls == list(bridge.CAPABILITIES)
