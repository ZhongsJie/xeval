def test_default_summary_is_readable_and_has_viewer_instructions(tmp_path, capsys):
    from xeval.cli.presentation import print_summary

    summary = {
        "directory": str(tmp_path),
        "batch_id": "batch",
        "planned": 1,
        "started": 1,
        "passed": 0,
        "pass_rate": 0,
        "execution": {"error": 1},
        "trials": [
            {
                "task_id": "[red]task",
                "iteration": 1,
                "execution_status": "error",
                "assessment_status": "completed",
                "evaluation_status": "indeterminate",
                "duration": 30,
                "error": "Execution failed: x-agent request failed (ReadTimeout)",
            }
        ],
    }
    print_summary(summary)
    output = capsys.readouterr().out
    assert "Evaluation finished" in output
    assert "ReadTimeout" in output
    assert "NO_PROXY" in output
    assert "xeval report" in output
    assert "Batch: batch" in output
    assert "[red]task" in output
    assert '"trials":' not in output
