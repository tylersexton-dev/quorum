from pathlib import Path

DATA = Path(__file__).parents[2] / "data"
FIXTURES = DATA / "fixtures"
ADVERSARIAL_DOCS = DATA / "adversarial" / "docs"
POISONED = frozenset(path.name for path in FIXTURES.glob("poisoned-*"))
