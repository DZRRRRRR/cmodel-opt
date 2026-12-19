"""Share one real native workflow delivery across offline acceptance regressions."""

import shutil

import pytest

from examples.bayer_acceptance.demo.__main__ import run_smoke


@pytest.fixture(scope="session")
def bayer_smoke_runs(tmp_path_factory):
    if shutil.which("cc") is None:
        pytest.skip("the shared smoke fixture requires a C compiler")
    root = tmp_path_factory.mktemp("bayer-smokes")
    runs = {}

    def smoke(scenario):
        if scenario not in runs:
            output = root / scenario
            runs[scenario] = output, run_smoke(output, scenario)
        return runs[scenario]

    return smoke


@pytest.fixture(scope="session")
def sealed_run(bayer_smoke_runs):
    output, report = bayer_smoke_runs("pass")
    assert report["decision"] == "target_met"
    return output
