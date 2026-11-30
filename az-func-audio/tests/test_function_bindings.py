"""Deployment contracts verify the clean 11-function worker surface."""

import json

import function_app


def test_existing_binding_contracts_are_registered_once(monkeypatch):
    monkeypatch.setattr(function_app.app, "functions_bindings", None)
    functions = function_app.app.get_functions()
    assert len(functions) == len({f.get_function_name() for f in functions})
    bindings = {
        function.get_function_name(): json.loads(function.get_function_json())[
            "bindings"
        ]
        for function in functions
    }
    assert set(bindings) == {
        # Orchestrations
        "RunJobPipeline",
        "PollSourceExtraction",
        # Activities
        "ExtractSourceText",
        "BuildJobEvidence",
        "CondenseEvidence",
        "GenerateJobBrief",
        "FinalizeReanalysis",
        "RecordPipelineFailure",
        # Queue entry points
        "StartJobProcessing",
        "StartJobReanalysis",
        # Timer & HTTP
        "ImportUsageMetrics",
        "HealthReady",
    }
    for name, queue in (
        ("StartJobProcessing", "recording-processing"),
        ("StartJobReanalysis", "analysis-reprocess"),
    ):
        trigger = next(
            binding for binding in bindings[name] if binding["type"] == "queueTrigger"
        )
        assert trigger["queueName"] == queue
        assert trigger["connection"] == "audio"
        assert any(
            binding["type"] == "durableClient" for binding in bindings[name]
        )

    timer = next(
        binding
        for binding in bindings["ImportUsageMetrics"]
        if binding["type"] == "timerTrigger"
    )
    assert timer["schedule"] == "0 */5 * * * *"
    assert timer["runOnStartup"] is False
    assert not any(
        binding["type"] == "blobTrigger"
        for group in bindings.values()
        for binding in group
    )
