"""Source references must match the evidence in the analysis."""

import pytest


@pytest.mark.parametrize(
    "analysis",
    [
        "A claim without sources.",
        "Claim [D3]. Conflicting information: none.",
        "Claim [D1]. Conflicting information: none.",
    ],
)
def test_analysis_without_all_valid_source_markers_is_rejected(analysis):
    from analysis.sources import validate_source_references

    documents = [{"source_id": "D1", "status": "processed"}, {"source_id": "D2", "status": "processed"}]
    with pytest.raises(ValueError, match="source references"):
        validate_source_references(analysis, documents)


def test_conflict_analysis_has_both_source_references():
    from analysis.sources import validate_source_references

    documents = [{"source_id": "D1", "status": "processed"}, {"source_id": "D2", "status": "processed"}]
    validate_source_references(
        "## Conflicting information\nBudget: 10 million [D1] versus 12 million [D2].",
        documents,
    )
