"""Scheduled telemetry aggregation."""

import azure.functions as func

from core.telemetry import enabled, capture_exception, invocation_context, worker_span

blueprint = func.Blueprint()


@blueprint.function_name(name="ImportFeatureActivity")
@blueprint.timer_trigger(
    schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True
)
def import_feature_activity(
    timer: func.TimerRequest, context: func.Context = None
) -> None:
    if not enabled("SONIC_AGGREGATION_ENABLED"):
        return
    from usage.import_events import import_activity

    with invocation_context(context), worker_span("activity.import"):
        try:
            import_activity()
        except Exception as exc:
            capture_exception(exc)
            raise RuntimeError("Activity import failed") from None
