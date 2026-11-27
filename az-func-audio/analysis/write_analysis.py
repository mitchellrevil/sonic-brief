"""Write a brief from prepared text. Callers own job state and publication."""

from analysis.structured_review import (
    run_meeting_template_workflow,
    should_use_template_agent_workflow,
)
from analysis.sources import (
    SOURCE_INSTRUCTIONS,
    source_summary,
    validate_source_references,
)
from analysis.templates import build_ai_context, build_analysis_kwargs


async def write_analysis(
    transcript_text,
    *,
    prompt_text,
    template,
    settings,
    config,
    model_client,
    session_data=None,
    sources=(),
    original_prompt=None,
    instructions=None,
):
    if sources:
        prompt_text += "\n\n" + SOURCE_INSTRUCTIONS
    context = build_ai_context(
        user_prompt=prompt_text,
        base_prompt=original_prompt,
        instructions=instructions,
        session_data=session_data,
    )
    request = build_analysis_kwargs(
        conversation=transcript_text,
        context=context,
        prompt_metadata=template,
        settings=settings,
    )
    if should_use_template_agent_workflow(template):
        review = await run_meeting_template_workflow(
            config=config,
            inference_settings=request,
            transcript=transcript_text,
            prompt_text=prompt_text,
            prompt_metadata=template,
            session_data=session_data,
            instructions=instructions,
        )
        markdown = review.analysis_text
    else:
        markdown = model_client.analyze_conversation(**request).get("analysis_text")
    if not markdown:
        raise ValueError("Analysis service returned no text")
    if sources:
        validate_source_references(markdown, sources)
        markdown += source_summary(sources)
    return markdown
