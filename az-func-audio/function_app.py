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

    # Initialise telemetry before importing the bindings and their dependencies.
    from triggers import health, usage_import, processing, reanalysis

    from jobs.file_workflow import blueprint as file_workflow

    app = func.FunctionApp()
    app.register_functions(file_workflow)
    app.register_functions(health.blueprint)
    app.register_functions(usage_import.blueprint)
    app.register_functions(processing.blueprint)
    app.register_functions(reanalysis.blueprint)
    return app


app = create_app()
