"""Name -> implementation lookup, so config files can pick components by string.

Why this exists: a future dev swaps a component by editing one line of YAML
instead of editing code. This module is the mechanism plus the one table the
framework owns; a package with its own extension points makes its own tables
from `Registry` (model providers in `askback.providers.base`, the simulator's
agents, retrievers and tools in `askback_sim.registry`).

    from askback.core.registry import EVALUATORS

    @EVALUATORS.register("tone")
    class ToneEvaluator(Evaluator):
        ...

    # your config file -> evaluation.evaluators: [tone]

An installed package can provide one without being imported by hand: it names the class in the
`askback.evaluators` entry-point group, and `load_entry_points` registers it under the entry
point's name (docs/writing-an-evaluator.md).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from importlib.metadata import entry_points
from typing import Any, Generic, TypeVar

from .errors import RegistryError

T = TypeVar("T")

#: The entry-point group a package provides evaluators through.
EVALUATOR_GROUP = "askback.evaluators"


class Registry(Generic[T]):
    """A typed, self-documenting plugin table."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: dict[str, T] = {}
        self._plugins: dict[str, str] | None = None

    def register(self, name: str, obj: T | None = None) -> Callable[[T], T] | T:
        """Register `obj` under `name`. Usable as a decorator or a direct call."""
        key = name.strip().lower()

        def _add(target: T) -> T:
            if key in self._items:
                raise RegistryError(
                    f"{self.kind} '{key}' is already registered by "
                    f"{self._items[key]!r}. Pick a different name."
                )
            self._items[key] = target
            return target

        return _add if obj is None else _add(obj)

    def load_entry_points(self, group: str, check: Callable[[str, object], T]) -> dict[str, str]:
        """Register what `group` provides, once. Name -> the package and version it came from.

        `check` returns the object as this table's type, or raises saying why it is not one.
        Any failure is raised, and nothing is remembered, so asking again fails again: a plugin
        skipped quietly would look like a check that had nothing to report.
        """
        if self._plugins is not None:
            return dict(self._plugins)
        found: dict[str, str] = {}
        for point in sorted(entry_points(group=group), key=lambda p: (p.name, p.value)):
            dist = point.dist
            source = "package not recorded" if dist is None else f"{dist.name} {dist.version}"
            key = point.name.strip().lower()
            # A documented boundary: importing someone else's package can raise anything, or
            # call `sys.exit`, which uncaught would end the command as a success.
            try:
                if key in found:
                    raise RegistryError(f"already registered by {found[key]}")
                target = check(key, point.load())
                # The module may have registered the same object itself, with the decorator.
                if self._items.get(key) is not target:
                    self.register(key, target)
            except (Exception, SystemExit) as exc:
                raise RegistryError(
                    f"{self.kind} plugin '{point.name}' from {source} ({point.value}) could not "
                    f"be loaded: {type(exc).__name__}: {exc}. Fix or uninstall that package."
                ) from exc
            found[key] = source
        self._plugins = found
        return dict(found)

    def get(self, name: str) -> T:
        key = name.strip().lower()
        try:
            return self._items[key]
        except KeyError:
            raise RegistryError(
                f"Unknown {self.kind} '{name}'. Registered: {sorted(self._items) or '<none>'}"
            ) from None

    def names(self) -> list[str]:
        return sorted(self._items)

    def __contains__(self, name: str) -> bool:
        return name.strip().lower() in self._items

    def __iter__(self) -> Iterator[tuple[str, T]]:
        return iter(sorted(self._items.items()))

    def __len__(self) -> int:
        return len(self._items)


# The framework's own extension point. Import and decorate to extend.
EVALUATORS: Registry[Any] = Registry("evaluator")
