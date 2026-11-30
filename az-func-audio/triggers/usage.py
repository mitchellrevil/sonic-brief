"""Scheduled usage metrics import."""

import azure.functions as func

from core.observability import observed_invocation, raise_sanitized_failure
from core.telemetry import enabled

blueprint = func.Blueprint()


@blueprint.function_name(name="ImportUsageMetrics")
@blueprint.timer_trigger(
    schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True
)
def import_usage_metrics(
    timer: func.TimerRequest, context: func.Context = None
) -> None:
    if not enabled("SONIC_AGGREGATION_ENABLED"):
        return
    from usage.import_events import import_activity

    with observed_invocation(
        "ImportUsageMetrics", span_name="activity.import", context=context
    ):
        try:
            import_activity()
        except Exception as exc:
            raise_sanitized_failure(exc, "Activity import failed")
