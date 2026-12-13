"""One object that wires the pieces together for the API, the Slack bot and the CLI."""

from __future__ import annotations

import os
from functools import cached_property
from pathlib import Path

from .borrowing_base import BorrowingBaseReport, compute_borrowing_base, load_rules
from .covenants import run_all
from .extract import get_extractor
from .metrics import LoanBook
from .qa import Answer, get_qa
from .schema import Covenant, CovenantResult

def _default_data_dir() -> Path:
    if os.environ.get("CG_DATA_DIR"):
        return Path(os.environ["CG_DATA_DIR"])
    repo = Path(__file__).resolve().parent.parent / "data"   # editable install / source checkout
    return repo if repo.exists() else Path.cwd() / "data"     # regular install: run from the repo folder


DATA_DIR = _default_data_dir()


class Facility:
    def __init__(self, data_dir: Path = DATA_DIR, agreement: str = "demo_facility", rules_path: Path | None = None):
        self.data_dir = Path(data_dir)
        self.agreement_path = self.data_dir / "agreements" / f"{agreement}.txt"
        self.rules = load_rules(rules_path)
        self.book = LoanBook.from_dir(self.data_dir, as_of=str(self.rules["facility"]["as_of"]))

    @cached_property
    def agreement_text(self) -> str:
        return self.agreement_path.read_text()

    @cached_property
    def covenants(self) -> list[Covenant]:
        return get_extractor().extract(self.agreement_text)

    def results(self) -> list[CovenantResult]:
        return run_all(self.book, self.covenants)

    def borrowing_base(self) -> BorrowingBaseReport:
        return compute_borrowing_base(self.book, self.rules)

    @cached_property
    def qa(self):
        return get_qa(self.book)

    def ask(self, question: str) -> Answer:
        return self.qa.ask(question)
