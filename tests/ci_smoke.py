"""Generate offline baseline/candidate artifacts through the production harness.

Run with `uv run --frozen python -m tests.ci_smoke OUTPUT`. No network clients,
real credentials or scoring models are acquired. The artifacts exercise the
same Suite and gate contracts used for explicitly configured business runs.
"""

import argparse
import asyncio
from pathlib import Path

from tests.integration.test_architecture import CanonicalAgent, connection
from tests.unit.evaluation.test_experiments import identity
from xeval.application.service import run_evaluation
from xeval.config.suites import load_suite
from xeval.domain.tasks import BatchOptions
from xeval.storage.artifacts import write_json


async def generate(output: Path) -> None:
    """Write independent complete summaries at the artifact root for CI jobs."""
    source = Path(__file__).resolve().parents[1] / "examples" / "suites" / "fixture-smoke.yaml"
    suite, tasks = load_suite(source)
    for name, version in (("baseline", "fixture-v1"), ("candidate", "fixture-v2")):
        summary = await run_evaluation(
            tasks,
            BatchOptions(repeat=2),
            connection(),
            output / "executions",
            lambda _: CanonicalAgent(),
            experiment=identity(target_version=version),
            suite=suite,
        )
        directory = output / name
        directory.mkdir(parents=True, exist_ok=True)
        write_json(directory / "summary.json", summary)


def main() -> None:
    """Parse the output root and generate reproducible fixture-only artifacts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    asyncio.run(generate(arguments.output))


if __name__ == "__main__":
    main()
