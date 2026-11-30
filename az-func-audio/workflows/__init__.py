"""Unified Durable Functions orchestration and activity bindings."""

import azure.durable_functions as df

from workflows.activities import register_activities
from workflows.orchestrators import register_orchestrators

blueprint = df.Blueprint()
register_orchestrators(blueprint)
register_activities(blueprint)
