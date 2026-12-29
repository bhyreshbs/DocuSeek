"""How the pipeline reports progress. The pipeline calls a function; it doesn't know what shows it."""

from collections.abc import Callable

# Called with the stage name, how many are done, and the total. It may raise Cancelled to stop the work.
OnProgress = Callable[[str, int, int], None]


class Cancelled(Exception):
    """Raised from a progress callback when the user has stopped the work."""


def ignore(stage: str, current: int, total: int) -> None:
    """The default callback: do nothing."""
