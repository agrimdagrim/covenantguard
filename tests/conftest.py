from pathlib import Path

import pytest

from covenantguard.metrics import LoanBook
from covenantguard.service import Facility
from covenantguard.synth import generate_all


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("data")
    generate_all(d, n_loans=2000, n_eval=10)
    return d


@pytest.fixture(scope="session")
def book(data_dir) -> LoanBook:
    return LoanBook.from_dir(data_dir)


@pytest.fixture(scope="session")
def facility(data_dir) -> Facility:
    return Facility(data_dir)
