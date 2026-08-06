"""Tests for the pipeline state models."""
from src.core.state import PipelineState, PipelineStateModel, merge_dicts


class TestMergeDicts:
    def test_merge_basic(self):
        a = {"repo1": "diff1"}
        b = {"repo2": "diff2"}
        result = merge_dicts(a, b)
        assert result == {"repo1": "diff1", "repo2": "diff2"}

    def test_merge_overwrite(self):
        a = {"repo1": "old"}
        b = {"repo1": "new"}
        result = merge_dicts(a, b)
        assert result == {"repo1": "new"}


class TestPipelineStateModel:
    def test_defaults(self):
        state = PipelineStateModel()
        assert state.pipeline_id == ""
        assert state.input_mode == "jira"
        assert state.status == "starting"
        assert state.quality_score == 0.0
        assert state.log_events == []
        assert state.total_input_tokens == 0

    def test_from_dict(self):
        data = {
            "pipeline_id": "abc123",
            "input_mode": "text",
            "status": "running",
            "quality_score": 0.85,
        }
        state = PipelineStateModel(**data)
        assert state.pipeline_id == "abc123"
        assert state.quality_score == 0.85

    def test_extra_fields_allowed(self):
        """During migration, extra fields should not cause validation errors."""
        data = {
            "pipeline_id": "test",
            "unknown_field": "should not crash",
        }
        state = PipelineStateModel(**data)
        assert state.pipeline_id == "test"