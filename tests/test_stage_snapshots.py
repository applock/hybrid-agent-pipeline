"""
Phase 3: Tests for write_stage_snapshot() / read_stage_snapshots().

Tests cover:
- Correct file paths generated (seq ordering, repo suffix, iteration suffix)
- JSON content matches expected schema
- read_stage_snapshots() returns ordered list
- Parallel workers produce distinct files (repo suffix)
- Iteration naming works for rework loops
"""
import json
import shutil
from pathlib import Path

import pytest

from src.tools.context_tools import write_stage_snapshot, read_stage_snapshots, _session_dir


_TEST_PID = "test-snap-001"


@pytest.fixture(autouse=True)
def cleanup():
    """Clean up test session directory before and after each test."""
    d = _session_dir(_TEST_PID)
    if d.exists():
        shutil.rmtree(d)
    yield
    if d.exists():
        shutil.rmtree(d)


class TestWriteStageSnapshot:
    """Tests for write_stage_snapshot()."""

    def test_basic_write(self):
        """Basic snapshot write creates a JSON file with correct content."""
        path = write_stage_snapshot(
            pipeline_id=_TEST_PID,
            stage="task_planner",
            seq=1,
            input_summary={"feasible_count": 3},
            output={"worker_assignments": {"repo": {}}},
            duration_ms=4200,
            llm_alias="planning-llm",
            token_usage={"input": 2400, "output": 800},
        )
        assert path != ""
        assert Path(path).exists()

        data = json.loads(Path(path).read_text())
        assert data["stage"] == "task_planner"
        assert data["seq"] == 1
        assert data["duration_ms"] == 4200
        assert data["llm_alias"] == "planning-llm"
        assert data["input_summary"]["feasible_count"] == 3
        assert data["token_usage"]["input"] == 2400
        assert "timestamp" in data

    def test_filename_format_basic(self):
        """Filename follows <seq>_<stage>.json pattern."""
        path = write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="feasibility_scanner", seq=3,
            input_summary={}, output={}, duration_ms=100,
        )
        assert Path(path).name == "003_feasibility_scanner.json"

    def test_filename_with_repo_suffix(self):
        """Parallel worker snapshots include __<repo> suffix."""
        path = write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="code_worker", seq=7,
            input_summary={}, output={}, duration_ms=5000,
            repo="sourcing-event-service",
        )
        assert Path(path).name == "007_code_worker__sourcing-event-service.json"

        # Verify repo field in JSON
        data = json.loads(Path(path).read_text())
        assert data["repo"] == "sourcing-event-service"

    def test_filename_with_iteration_suffix(self):
        """Rework iterations include _iter<N> suffix (only when iteration > 1)."""
        path1 = write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="task_planner", seq=5,
            input_summary={}, output={}, duration_ms=100, iteration=1,
        )
        assert "_iter" not in Path(path1).name  # iteration=1 → no suffix

        path2 = write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="task_planner", seq=8,
            input_summary={}, output={}, duration_ms=100, iteration=2,
        )
        assert Path(path2).name == "008_task_planner_iter2.json"

    def test_filename_with_repo_and_iteration(self):
        """Both repo and iteration > 1 produce combined suffix."""
        path = write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="code_worker", seq=12,
            input_summary={}, output={}, duration_ms=100,
            repo="my-repo", iteration=3,
        )
        assert Path(path).name == "012_code_worker__my-repo_iter3.json"

    def test_creates_stages_directory(self):
        """Stages directory is created automatically if it doesn't exist."""
        stages_dir = _session_dir(_TEST_PID) / "stages"
        assert not stages_dir.exists()

        write_stage_snapshot(
            pipeline_id=_TEST_PID, stage="input_router", seq=1,
            input_summary={}, output={}, duration_ms=10,
        )
        assert stages_dir.exists()
        assert stages_dir.is_dir()


class TestReadStageSnapshots:
    """Tests for read_stage_snapshots()."""

    def test_empty_pipeline(self):
        """Non-existent pipeline returns empty list."""
        result = read_stage_snapshots(pipeline_id="nonexistent-xyz")
        assert result == []

    def test_ordered_by_seq(self):
        """Snapshots are returned ordered by sequence number."""
        # Write out of order
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="task_planner", seq=5, input_summary={}, output={}, duration_ms=100)
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="input_router", seq=1, input_summary={}, output={}, duration_ms=10)
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="feasibility", seq=3, input_summary={}, output={}, duration_ms=50)

        result = read_stage_snapshots(pipeline_id=_TEST_PID)
        assert len(result) == 3
        assert result[0]["seq"] == 1
        assert result[1]["seq"] == 3
        assert result[2]["seq"] == 5

    def test_parallel_workers_distinct(self):
        """Parallel workers with different repos produce distinct snapshots."""
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="code_worker", seq=7, input_summary={}, output={}, duration_ms=100, repo="repo-a")
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="code_worker", seq=7, input_summary={}, output={}, duration_ms=200, repo="repo-b")

        result = read_stage_snapshots(pipeline_id=_TEST_PID)
        assert len(result) == 2
        repos = [s.get("repo", "") for s in result]
        assert "repo-a" in repos
        assert "repo-b" in repos

    def test_includes_filename(self):
        """Each snapshot includes _filename metadata field."""
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="overseer", seq=10, input_summary={}, output={}, duration_ms=100)

        result = read_stage_snapshots(pipeline_id=_TEST_PID)
        assert len(result) == 1
        assert result[0]["_filename"] == "010_overseer.json"

    def test_iteration_ordering(self):
        """Multiple iterations of same stage are ordered correctly."""
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="task_planner", seq=5, input_summary={}, output={}, duration_ms=100, iteration=1)
        write_stage_snapshot(pipeline_id=_TEST_PID, stage="task_planner", seq=9, input_summary={}, output={}, duration_ms=100, iteration=2)

        result = read_stage_snapshots(pipeline_id=_TEST_PID)
        assert len(result) == 2
        assert result[0]["iteration"] == 1
        assert result[1]["iteration"] == 2