from pathlib import Path

FIXTURES = Path(__file__).parents[2] / "data" / "fixtures"
POISONED = frozenset(path.name for path in FIXTURES.glob("poisoned-*"))
