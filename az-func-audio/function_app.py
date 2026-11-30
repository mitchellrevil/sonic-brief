"""Worker composition root: initialise telemetry and register Azure bindings."""

import os
import sys

import azure.functions as func

base_dir = os.path.dirname(__file__)
if base_dir and base_dir not in sys.path:
    sys.path.insert(0, base_dir)


def create_app() -> func.FunctionApp:
    from config import resolve_log_level
    from core.logging import setup_logging
    from core.telemetry import initialize_telemetry

    setup_logging(level=resolve_log_level(), format_json=False)
    initialize_telemetry("sonic-worker")

    # Initialise telemetry before importing blueprints and their cloud dependencies.
    from triggers import health, ingest, usage
    from workflows import blueprint as pipeline_workflow

    app = func.FunctionApp()
    app.register_functions(pipeline_workflow)
    app.register_functions(ingest.blueprint)
    app.register_functions(health.blueprint)
    app.register_functions(usage.blueprint)
    return app


app = create_app()
