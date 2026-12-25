---
title: "EP-0005: Controlled Descent & Decision-Tree Metrics for combine()"
description: "Add composable stop_when boundary predicates, parentless PathContext, and decision-tree boundary metrics to operators.combine()."
icon: lucide/git-branch
status: draft
---

# EP-0005: Controlled Descent & Decision-Tree Metrics for `combine()`

| Field | Value |
| :--- | :--- |
| **EP** | 0005 |
| **Title** | Controlled Descent & Decision-Tree Metrics for combine() |
| **Author** | Eran Rivlis & Antigravity |
| **Sponsor** | Eran Rivlis |
| **Delegate** | The MappingTools Council |
| **Status** | Draft |
| **Type** | Standards Track |
| **Created** | 2026-12-23 |
| **Updated** | 2026-12-24 |

## Abstract

This proposal adds controlled recursive descent and decision-tree boundary metrics to `mappingtools.operators.combine()`,
implementing the first architectural phase concluded in [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
Callers supply an optional keyword-only `stop_when: StopPredicate | None = None` predicate receiving matching container
pairs `(t1, t2)` and a frozen, parentless `PathContext(lineage)` coordinate to halt recursion at selected `dict` or
`list` nodes and resolve them as singular atoms. Concurrently, decision metrics are reframed from mirroring the *output
data tree* to mirroring the *decision tree*, fixing conflict erasure on container-returning resolutions and
`Resolver.MARK` nullification without requiring a breaking flat-map redesign.

## Motivation

Today, `mappingtools.operators.combine()` conflates **representation** ("is this value a concrete `dict` or `list`?")
with **semantics** ("should this subtree be merged recursively, or treated as an indivisible Value Object?"). In real
JSON-like payloads, that conflation produces corrupted merges:

- **Value Objects (`dict`):** `{'amount': 100, 'currency': 'USD'}` combined with `{'amount': 90, 'currency': 'EUR'}`
  should resolve wholesale when treated as an atomic price, rather than inviting partial field-wise hybrids when keys
  differ (e.g., `{'lat': 32.08, 'lon': 34.78}` vs. `{'lat': 40.71, 'lon': -74.00, 'alt': 10}`).
- **Discriminated Unions (`dict`):** `{'type': 'circle', 'r': 5}` combined with `{'type': 'rect', 'w': 3, 'h': 4}`
  currently merges incompatible variant fields into `{'type': 'rect', 'r': 5, 'w': 3, 'h': 4}`.
- **Whole-Value Sequences (`list`):** Coordinates `[x, y, z]` or roles `['admin', 'ops']` combined with `['viewer']`
  currently zip positionally into `['viewer', 'ops']`, destroying set/tuple semantics.
- **Empty-Collection Duality & Metric Black Hole (`{}` / `[]`):** Today, empty collections are always treated as
  zero-child internal branches (Monoid identity $\emptyset$), never as trivial terminal values:
  - `combine({'tags': ['admin']}, {'tags': []}, op=Resolver.LAST)` descends into `(['admin'], [])` and returns
    `['admin']` (and `FIRST([], ['admin'])` returns `['admin']`), preventing callers from expressing an explicit empty
    collection as a winning reset/clear value.
  - `combine({}, {'a': {}}, decision_metrics=[DecisionMetric.CHANGELOG, DecisionMetric.CHANGE_COUNT])` produces
    `{'a': {}}` with no `'added'` marker and change count `0`, because descending into `{}` visits zero leaves.

Meanwhile, existing container-returning conflict handling inside `_combine()` (`operators.py`) breaks decision metrics:

- When a conflict resolves to a `dict` or `list` (e.g., `{'a': {'b': 1}}` vs. `{'a': 2}` under `Resolver.FIRST`),
  `_combine()` calls `DecisionMetric.calculate(resolved, side, ...)`, which walks the winning container's leaves
  against `MISSING` and reports `'clean'` / `0` — silently erasing the structural conflict from `AUDIT` and
  `CONFLICT_COUNT`.
- `Resolver.MARK` returns a newly constructed `dict` (`{'__conflict__': (first, last)}`), which hits
  `nullified_result()` and turns `AUDIT` and `CONFLICT_COUNT` into `{'__conflict__': None}` even for scalar conflicts.

Stopping descent at composite `dict`/`list` atoms would trigger that exact erasure path for every atomic node unless
metrics respect atom and conflict boundaries.

## Rationale

This design reflects the architectural synthesis of [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md)
evaluated against the Council Framework:

- **Symmetry (Noether):** *Topology* (where recursion stops, via `stop_when`) is separated cleanly from *algebra* (how
  conflicts resolve, via `op`) and *observation* (how decisions are measured, via `decision_metrics`). Reframing nested
  metrics around the **decision tree** restores a single invariant: every conflict resolution produces exactly one metric
  entry at the coordinate where the resolver executed.
- **Clarity (Feynman):** Negative polarity (`stop_when`, where `True` means *stop descending and call `op`*) matches how
  callers naturally state boundaries (`stop_when=AtKey('tags') | MaxDepth(2)`), avoids De Morgan double negatives
  (`~AtKey('tags') & ~MaxDepth(2)`), and removes the polarity ambiguity of names like `traversal_predicate`.
- **Efficiency (Shannon):** When `stop_when is None`, `_combine()` executes the existing fast path with zero
  `PathContext` allocation. Unilateral metric walks can also be collapsed into a single pass over surviving subtrees
  ($O(N)$ across $K$ requested metrics instead of $O(K \cdot N)$).
- **Safety (The Golem):** JSON inputs remain pure (no wrapper nodes), `PathContext` is frozen and parentless (no
  reference-leak hazards), and no global registry or implicit state is introduced.
- **Falsifiability (Popper):** Every boundary axis, root-level stopping behavior, `Resolver.MARK` metric fidelity, and
  relational non-associativity case maps to explicit falsifiable tests.
- **Consistency (Russell):**
  - **Parentless `PathContext` over unary `TraversalContext`:** [EP-0003](EP-0003-context-aware-traversal.md)'s
    `TraversalContext(key, parent, lineage, depth)` assumes a single `parent`, which is ill-typed for binary `combine()`
    (two parents). A parentless `PathContext(lineage)` generalizes symmetrically to unary, binary, and N-ary operations.
  - **Pure `Lens` vs. composable `StopRule`s:** `Lens` is a single-focus optic obeying the Lens Laws over opaque
    `(getter, setter)` closures; it cannot express wildcards (`users[*].address`), depth limits, shapes, or relational
    predicates. `StopRule` borrows `/` for vertical path composition and pairs it with `&`, `|`, and `~` for horizontal
    Boolean composition without corrupting `Lens`.
  - **Axis 4 breaks Monoid associativity:** Relational stopping rules are not associative. With
    `stop_when=DiffKey('type')` and `op=Resolver.LAST`:
    - $A =$ `{'type': 'circle', 'r': 5, 'color': 'red'}`
    - $B =$ `{'type': 'rect', 'w': 3}`
    - $C =$ `{'type': 'circle', 'r': 10}`
    - $((A \oplus B) \oplus C) = C$ (`'color'` lost because $A \oplus B$ stops and returns $B$), whereas
    - $(A \oplus (B \oplus C)) = A \oplus C =$ `{'type': 'circle', 'r': 10, 'color': 'red'}` (descends).
    Relational boundaries therefore apply to left-fold patch semantics, not parallel/associative reductions.
- **Option C now, Option C+ later:** Starting with a boolean `stop_when` and a single uniform `op` keeps the API small.
  If heterogeneous per-field policies are needed later (e.g., unioning `'tags'` while last-wins-replacing `'coords'` in
  one pass), a context-aware `RouteResolver` can occupy the `op` slot while reusing the exact same `StopRule`
  predicates with zero throwaway design.
- **Why Path A supersedes the flat-map metrics redesign alternative:** Reframing nested metric trees to stop at
  decision boundaries fixes the container-conflict erasure and `Resolver.MARK` bugs while preserving `combine()`'s
  signature and nested ergonomics — avoiding the breaking flat-map schema change, mandatory subtree cloning, silent
  callback sandboxing, and experimental `visitors` dependency bundled in the earlier (now removed) flat-map redesign
  draft.

### Inductive JSON Tree Taxonomy & Real-World Regimes

Modeling JSON trees inductively clarifies why traversal needs composable presets rather than a single hardcoded policy:

- **Trivial base cases (height $0$):** A scalar, an empty mapping (`{}`), or an empty sequence (`[]`).
- **Non-trivial nodes (height $\ge 1$):** Non-empty collections split into two addressing flavors:
  - **Mappings (explicit addressing, `k -> v`):** Elements align by key identity, so descending is usually right —
    stopping only for coupled Value Objects, disjoint variants, or explicit empty resets.
  - **Sequences (implicit addressing, `0, 1, ...`):** Positional zipping assumes index `i` in `t1` names the same entity
    as index `i` in `t2`. That holds for fixed-slot vectors or aligned series, but rarely for tags, roles, or entity
    arrays — making wholesale replacement or unioning the common case.
- **Three real-world traversal regimes:**
  1. **Deep Structural (`DEEP`, `stop_when=None`):** Current `combine()` default; descends into every `dict` and `list`
     (tensors, aligned grids, recursive tree algebra).
  2. **Mapping-Only / RFC 7396 (`StopRule.MAPPINGS_ONLY`):** Config and document trees (`OfType(list)`); descends into
     all `dict`s and treats every `list` as atomic.
  3. **Shallow / Entity Record (`StopRule.SHALLOW`):** DTOs, database rows, and REST resources (`MaxDepth(1)`); descends
     into the root collection only and treats every nested collection as atomic unless explicitly opted in.
- **Top-down `depth` vs. bottom-up `height` symmetry:** `MaxDepth(d)` bounds recursion downward from the root, whereas
  `FlatCollection()` bounds upward from leaves (height $\le 1$: every element is trivial — scalar or empty collection),
  unifying scalar lists (`['admin', 'ops']`) and flat Value Object mappings (`{'amount': 100, 'currency': 'USD'}`) under
  one structural rule.
- **Blacklist vs. whitelist closure law:** Blacklist stop-sets are **downward-closed** automatically (stopping at
  `('user',)` stops everything beneath it). Whitelist descend-sets must be **upward-closed (ancestor-prefix-closed)**:
  under `SHALLOW`, naive `MaxDepth(1) & ~At('user', 'profile')` stops at `('user',)` and never reaches `('user',
  'profile')`. Opting into `('user', 'profile')` logically requires descending through `()` and `('user',)` while
  keeping sibling `('user', 'address')` atomic — and distinguishing exact node opt-in (`At(...)`) from full subtree
  opt-in (`Under(...)`).

## Specification

### 1. Module Placement

| Symbol | Module | Purpose |
| :--- | :--- | :--- |
| `PathContext` | `mappingtools.traversal` | Immutable, parentless coordinate descriptor |
| `Container`, `StopPredicate` | `mappingtools.traversal` | Typed protocol for binary descent boundaries |
| `ANY`, `StopRule` | `mappingtools.traversal` | Composable boundary rule base class and wildcard sentinel |
| `OfType`, `FromRegistry` | `mappingtools.traversal` | Axis 1 (type-based) rules |
| `At`, `Under`, `AtKey`, `MaxDepth` | `mappingtools.traversal` | Axis 2 (path/depth) rules |
| `HasKeys`, `IsEmpty`, `FlatCollection`, `ScalarList` | `mappingtools.traversal` | Axis 3 (shape/content) rules |
| `DiffKey` | `mappingtools.traversal` | Axis 4 (relational/binary) rule |
| `StopRule.MAPPINGS_ONLY`, `StopRule.SHALLOW`, `StopRule.shallow(...)` | `mappingtools.traversal` | Real-world presets and prefix-closed whitelist factory |
| `combine(..., *, stop_when=None)` | `mappingtools.operators` | Keyword-only stopping hook and decision-tree metrics |

All symbols use standard domain and traversal terminology; zero runtime dependencies are added.

### 2. `PathContext`

```python
@dataclass(frozen=True, slots=True)
class PathContext:
    """Immutable coordinate describing the current traversal node from the root."""

    lineage: tuple[Any, ...] = ()

    @property
    def depth(self) -> int:
        """Nesting depth of the current node (0 at the root)."""
        return len(self.lineage)

    @property
    def key(self) -> Any | None:
        """Immediate parent key or list index, or None at the root."""
        return self.lineage[-1] if self.lineage else None

    def child(self, segment: Any) -> 'PathContext':
        """Return a new PathContext extended by one key or list index."""
        return PathContext((*self.lineage, segment))

    @property
    def lens(self) -> 'Lens[Any, Any]':
        """Lazily build a Lens focusing from the root to this lineage."""
        from mappingtools.optics.lens import Lens

        if not self.lineage:
            return Lens(lambda s: s, lambda _s, v: v)
        return Lens.path(*self.lineage)
```

`PathContext` holds no parent container reference, preventing memory retention if callers log or store contexts.

### 3. `StopPredicate` Protocol

```python
Container: TypeAlias = dict[Any, Any] | list[Any]

class StopPredicate(Protocol):
    def __call__(self, t1: Container, t2: Container, ctx: PathContext) -> bool:
        """Return True to halt recursive descent and resolve (t1, t2) as an atom."""
        ...
```

Contract invariants:

1. **Invocation domain:** Called **only** when both `t1` and `t2` are matching traversable containers — `(dict, dict)`
   or `(list, list)`. Never called on `MISSING`, scalars, or mismatched container types (`dict` vs. `list`), which
   already go straight to conflict resolution.
2. **Root evaluation:** Evaluated at the root (`ctx.lineage == ()`, `ctx.depth == 0`) when both inputs are matching
   containers, preserving base-case symmetry.
3. **Zero-overhead fast path:** When `stop_when is None`, `_combine()` does not construct `PathContext` instances.
4. **Pure predicate:** Returning a truthy value halts descent and passes `(t1, t2)` to `op(t1, t2)`; falsy allows
   normal recursive descent.

### 4. Composable `StopRule` Algebra Across All Four Axes

`StopRule` implements `StopPredicate` and supports horizontal Boolean combinators:

- `r1 | r2` — logical OR (stop if either matches, short-circuiting).
- `r1 & r2` — logical AND (stop only if both match, short-circuiting).
- `~r` — logical NOT (negates the rule).
- `StopRule.from_callable(fn)` — wraps a plain `(t1, t2, ctx) -> bool` callable so it composes with `&`, `|`, and `~`.

Built-in rules cover all four axes of atomicity:

| Axis | Rule | Behavior |
| :--- | :--- | :--- |
| **1. Type** | `OfType(*types)` | Stops when `isinstance(t1, types)` or `isinstance(t2, types)` (e.g., `OfType(list)`). |
| **1. Type** | `FromRegistry(registry)` | Stops when `TraversalModeRegistry.resolve(...)` maps either container type to `TraversalMode.LEAF`. |
| **2. Path / Depth** | `At(*segments)` | Matches exact `ctx.lineage`; supports `ANY` single-segment wildcard and vertical `/` chaining (`At('users') / ANY / 'address'`). |
| **2. Path / Depth** | `Under(*segments)` | Matches `ctx.lineage` when equal to or nested beneath the segment prefix; supports `ANY` and `/` chaining (`Under('metadata')`, `Under('users') / ANY / 'settings'`). |
| **2. Path / Depth** | `AtKey(*keys)` | Stops whenever `ctx.key in keys` at any depth (never matches root where `ctx.key is None`). |
| **2. Path / Depth** | `MaxDepth(depth)` | Stops when `ctx.depth >= depth`. |
| **3. Shape / Content** | `HasKeys(*keys)` | Stops when both are `dict`s and either contains all specified keys (Value Object shape detection). |
| **3. Shape / Content** | `IsEmpty()` | Stops when either container is empty (`not t1 or not t2`), switching `{}`/`[]` from Monoid identity semantics to explicit-value semantics. |
| **3. Shape / Content** | `FlatCollection()` | Stops when both containers have structural height $\le 1$ (every element is trivial: a non-container scalar or an empty `dict`/`list`). |
| **3. Shape / Content** | `ScalarList()` | Convenience alias for `OfType(list) & FlatCollection()` (lists containing only trivial elements). |
| **4. Relational** | `DiffKey(key)` | Stops when both are `dict`s and `key` is present with unequal values (or present on only one side), handling discriminated unions. |

Rules that inspect only one node (Axes 1–3) also expose `is_unary = True` and a helper
`matches_unilateral(node: Container, ctx: PathContext) -> bool` so downstream unilateral metric traversal can opt in
cleanly (see Open Questions).

#### Traversal Presets & Whitelist Factory

To cover the three real-world JSON regimes without breaking `combine()`'s default (`stop_when=None`):

- **`StopRule.MAPPINGS_ONLY`** — `OfType(list)`. Descends into all `dict`s while treating all `list`s as atomic
  (RFC 7396 config/document merge patch semantics).
- **`StopRule.SHALLOW`** — `MaxDepth(1)`. Descends into the root collection only; every child collection is treated as
  an atom (Entity / DTO / DB-row record semantics).
- **`StopRule.shallow(*, descend_into: Iterable[At | Under] = ()) -> StopRule`** — Whitelist factory for shallow merges
  with explicit opt-ins. Always descends at root (`depth == 0`) and computes automatic **ancestor-prefix closure** for
  every `At` and `Under` rule (including `ANY` wildcards), opening every strict prefix while keeping all non-selected
  sibling subtrees atomic:
  - An `At(*segments)` entry opens any `lineage` matching `segments[:len(lineage)]` (so `At('user') / 'profile'` opens
    `('user',)` and `('user', 'profile')`, while stopping at `('user', 'address')` and `('user', 'profile', 'bio')`).
  - An `Under(*segments)` entry opens any `lineage` sharing the prefix up to `min(len(lineage), len(segments))` (so
    `Under('metadata')` opens `('metadata',)` and every collection beneath it).

### 5. `combine()` Signature Update

```python
@overload
def combine(
        tree1: Tree[T] | Missing = MISSING,
        tree2: Tree[T] | Missing = MISSING,
        op: Combine | ResolverType = Resolver.LAST,
        decision_metrics: None = None,
        *,
        stop_when: StopPredicate | None = None,
) -> Tree[T] | Any: ...

@overload
def combine(
        tree1: Tree[T] | Missing = MISSING,
        tree2: Tree[T] | Missing = MISSING,
        op: Combine | ResolverType = Resolver.LAST,
        decision_metrics: Iterable[DecisionMetric | Callable[[Any, Any, Any], Any]] = ...,
        *,
        stop_when: StopPredicate | None = None,
) -> tuple[Tree[T] | Any, dict[str, Tree[Any] | Any]]: ...
```

### 6. Execution Flow & Decision-Tree Metrics (Path A)

Inside `_combine(t1, t2, op, metric_ops, collect, stop_when, ctx)`:

1. **Both-sides-`MISSING` and unilateral short-circuit** remain first (preserving baseline behavior).
2. **Matching container check:** Before descending into `(dict, dict)` or `(list, list)`, evaluate:
   `if stop_when is not None and stop_when(t1, t2, ctx):`
   If `True`, skip recursion and jump directly to step 3 (conflict resolution).
   Otherwise, descend recursively, passing `ctx.child(k)` (for dicts) or `ctx.child(i)` (for lists) only when
   `stop_when is not None`.
3. **Conflict / atom resolution:** Call `resolved = op(t1, t2)`.
   - If `resolved is MISSING`, return `(MISSING, dict.fromkeys(metric_ops, MISSING))` when `collect` else `MISSING`.
   - **Remove the `isinstance(resolved, (dict, list))` re-entry / `nullified_result()` block.** When `collect` is `True`,
     evaluate every `metric_op(t1, t2, resolved)` directly once at the conflict or atom boundary.
   - This guarantees:
     - Stopping at `price` (`{'amount': 100, 'currency': 'USD'}` vs. `{'amount': 90, 'currency': 'EUR'}`) yields
       `metrics['CONFLICT_COUNT']['price'] == 1` and a conflict string in `metrics['AUDIT']['price']`.
     - `Resolver.MARK` on scalar conflict `(1, 99)` yields `combined == {'a': {'__conflict__': (1, 99)}}`,
       `metrics['AUDIT']['a'] == 'conflict: `1` vs `99` -> `{\'__conflict__\': (1, 99)}`'`, and
       `metrics['CONFLICT_COUNT']['a'] == 1` (instead of `{'__conflict__': None}`).
4. **Unilateral single-pass optimization (recommended alongside Path A):** Replace calling
   `DecisionMetric.calculate(t, side, v)` $K$ times per unilateral branch with one shared walk feeding all $K$ metric
   callbacks, reducing unilateral metric traversal from $O(K \cdot N)$ to $O(N)$ while keeping identical nested shapes.

## Backwards Compatibility

- **`stop_when=None` without `decision_metrics`:** 100% backwards-compatible; behavior and fast path are unchanged.
- **`stop_when=None` with `decision_metrics` (intentional pre-1.0 fix):** Container-returning conflicts (e.g., `dict`
  vs. scalar resolved via `Resolver.FIRST`, or `Resolver.MARK` returning a conflict dict) now emit a single metric
  entry at the conflict boundary instead of re-entering the winning container or nullifying metrics.
  - Three existing tests in `tests/operators/test_combine_with_metrics.py` (lines 109–160:
    `test_combine_mismatched_structures`, `test_combine_resolved_container_t2`, `test_combine_resolved_container_new`)
    intentionally change to assert boundary decisions (`{'a': 0}`, `{'a': 1}`, `{'a': None}`) rather than mirrored
    winning-container leaves.
- **`Resolver.VOID`:** Keys dropped by `Resolver.VOID` remain omitted from nested metric trees (accepted Path A
  trade-off).
- **`mappingtools` is pre-1.0 (`0.19.0`, Beta):** Document the metric boundary fix in `CHANGELOG.md` as a breaking
  behavioral correction in the minor release.

## How to Teach This / Documentation Plan

- **`docs/guide/operators.md`:** Add a *Controlled Descent (`stop_when`)* section covering all four axes, root stopping,
  plain lambdas vs. composable `StopRule`s, and updated decision-tree metric examples (including `Resolver.MARK`).
- **`docs/concepts.md`:** Clarify that Monoid associativity holds for default structural recursion and non-relational
  stopping rules, whereas relational (binary) `stop_when` rules obey left-fold patch semantics.
- **`docs/recipes.md`:** Add a practical recipe merging heterogeneous API/config payloads (Value Objects,
  discriminated unions, whole-value tag lists).
- **API Reference:** Ensure all new `mappingtools.traversal` docstrings follow Google style for `mkdocstrings`.

## Reference Implementation

```python
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeAlias

Container: TypeAlias = dict[Any, Any] | list[Any]

class _AnySegment:
    def __repr__(self) -> str:
        return 'ANY'

ANY = _AnySegment()


@dataclass(frozen=True, slots=True)
class PathContext:
    """Immutable coordinate describing the current traversal node from the root."""

    lineage: tuple[Any, ...] = ()

    @property
    def depth(self) -> int:
        return len(self.lineage)

    @property
    def key(self) -> Any | None:
        return self.lineage[-1] if self.lineage else None

    def child(self, segment: Any) -> 'PathContext':
        return PathContext((*self.lineage, segment))


class StopPredicate(Protocol):
    def __call__(self, t1: Container, t2: Container, ctx: PathContext) -> bool:
        """Return True to halt recursive descent and resolve (t1, t2) as an atom."""
        ...


class StopRule:
    """Composable boolean predicate implementing StopPredicate."""

    def __init__(self, predicate: StopPredicate) -> None:
        self._predicate = predicate

    def __call__(self, t1: Container, t2: Container, ctx: PathContext) -> bool:
        return bool(self._predicate(t1, t2, ctx))

    def __or__(self, other: StopPredicate) -> 'StopRule':
        return StopRule(lambda t1, t2, ctx: self(t1, t2, ctx) or bool(other(t1, t2, ctx)))

    def __and__(self, other: StopPredicate) -> 'StopRule':
        return StopRule(lambda t1, t2, ctx: self(t1, t2, ctx) and bool(other(t1, t2, ctx)))

    def __invert__(self) -> 'StopRule':
        return StopRule(lambda t1, t2, ctx: not self(t1, t2, ctx))


class At(StopRule):
    """Match a path lineage with optional ANY wildcards and '/' vertical composition."""

    def __init__(self, *segments: Any) -> None:
        self.segments = segments
        super().__init__(self._matches)

    def __truediv__(self, segment: Any) -> 'At':
        return At(*self.segments, segment)

    def _matches(self, _t1: Container, _t2: Container, ctx: PathContext) -> bool:
        if len(ctx.lineage) != len(self.segments):
            return False
        return all(pat is ANY or pat == actual for pat, actual in zip(self.segments, ctx.lineage, strict=True))


class Under(StopRule):
    """Match a path lineage at or beneath a prefix with optional ANY wildcards."""

    def __init__(self, *segments: Any) -> None:
        self.segments = segments
        super().__init__(self._matches)

    def __truediv__(self, segment: Any) -> 'Under':
        return Under(*self.segments, segment)

    def _matches(self, _t1: Container, _t2: Container, ctx: PathContext) -> bool:
        if len(ctx.lineage) < len(self.segments):
            return False
        return all(pat is ANY or pat == actual for pat, actual in zip(self.segments, ctx.lineage, strict=False))


class IsEmpty(StopRule):
    """Stop when either container is empty (explicit-value rather than identity semantics)."""

    is_unary = True

    def __init__(self) -> None:
        super().__init__(lambda t1, t2, _ctx: not t1 or not t2)


def _is_trivial(value: Any) -> bool:
    if isinstance(value, (dict, list)):
        return len(value) == 0
    return True


def _is_height_le_one(node: Container) -> bool:
    items = node.values() if isinstance(node, dict) else node
    return all(_is_trivial(item) for item in items)


class FlatCollection(StopRule):
    """Stop when both containers have structural height <= 1 (all elements trivial)."""

    is_unary = True

    def __init__(self) -> None:
        super().__init__(lambda t1, t2, _ctx: _is_height_le_one(t1) and _is_height_le_one(t2))


def _matches_prefix(segments: tuple[Any, ...], lineage: tuple[Any, ...], *, allow_descendants: bool) -> bool:
    if not allow_descendants and len(lineage) > len(segments):
        return False
    limit = min(len(lineage), len(segments))
    return all(pat is ANY or pat == actual for pat, actual in zip(segments[:limit], lineage[:limit], strict=True))


def shallow(*, descend_into: Iterable[At | Under] = ()) -> StopRule:
    """Build a prefix-closed shallow rule: descend at root and explicitly opted-in paths only."""
    rules = tuple(descend_into)

    def _should_stop(_t1: Container, _t2: Container, ctx: PathContext) -> bool:
        if ctx.depth == 0:
            return False
        for rule in rules:
            if _matches_prefix(rule.segments, ctx.lineage, allow_descendants=isinstance(rule, Under)):
                return False
        return True

    return StopRule(_should_stop)


class DiffKey(StopRule):
    """Stop when both dicts disagree on a discriminator key."""

    def __init__(self, key: Any) -> None:
        self.key = key
        super().__init__(self._matches)

    def _matches(self, t1: Container, t2: Container, _ctx: PathContext) -> bool:
        if not (isinstance(t1, dict) and isinstance(t2, dict)):
            return False
        has1, has2 = self.key in t1, self.key in t2
        if has1 != has2:
            return True
        return has1 and (type(t1[self.key]) is not type(t2[self.key]) or t1[self.key] != t2[self.key])
```

Minimum testing matrix for implementation:

- **Axis 1–4 rules:** `OfType`, `FromRegistry`, `At` (exact + `ANY` + `/` chaining), `Under` (prefix + `ANY` + `/`
  chaining), `AtKey`, `MaxDepth`, `HasKeys`, `IsEmpty`, `FlatCollection`, `ScalarList`, `DiffKey` (missing discriminator
  on one side vs. differing values vs. `True`/`1` types).
- **Empty-collection duality:** `combine({'tags': ['admin']}, {'tags': []}, op=Resolver.LAST)` and
  `combine({'tags': []}, {'tags': ['admin']}, op=Resolver.FIRST)` both with default (`stop_when=None`) and with
  `stop_when=IsEmpty()`.
- **`FlatCollection` height boundary:** height-1 dicts/lists (including trivial `{}` / `[]` children) stop, whereas
  height-2 nested structures descend.
- **Presets & whitelist closure:** `StopRule.MAPPINGS_ONLY`, `StopRule.SHALLOW`, and
  `StopRule.shallow(descend_into=[At('user') / 'profile', Under('metadata'), At('users') / ANY / 'profile'])` verifying
  ancestor opening, sibling stopping, exact `At` stopping beneath `'profile'`, `Under` subtree descent, and wildcard
  prefix closure.
- **Boolean combinators:** `|`, `&`, `~`, short-circuit evaluation, and `StopRule.from_callable`.
- **Root-level stopping:** `stop_when` returning `True` at `depth == 0`, `lineage == ()`.
- **Decision-tree metrics:** Atomic `dict`/`list` conflicts report `CONFLICT_COUNT == 1` and conflict `AUDIT`;
  `Resolver.MARK` preserves `AUDIT`/`CONFLICT_COUNT` instead of `{'__conflict__': None}`; container-returning
  conflicts match boundary decisions.
- **Associativity regression test:** Document and verify the `circle` / `rect` / `circle` non-associativity behavior
  under `DiffKey('type')`.
- **Benchmark:** Compare `stop_when=None` against baseline `combine()` to verify negligible/zero overhead.

## Rejected Ideas

1. **Data-side wrapper (`Atom(x)`):** Pollutes JSON payloads, requires wrap/unwrap passes, and cannot express Axis 4
   relational rules (`t1['type'] != t2['type']`).
2. **`TraversalModeRegistry`-only dispatch ([EP-0002](EP-0002-transformer-traversal-modes.md)):** Dispatches solely on
   Python `type`; cannot distinguish heterogeneous plain JSON `dict`s and `list`s (Axes 2, 3, and 4).
3. **Expanding `Lens` into a stopping operator:** `Lens` stores opaque `(getter, setter)` closures and must satisfy the
   single-focus Lens Laws. Wildcards, depth caps, shape checks, and binary predicates do not fit `Lens`.
4. **Positive polarity (`descend`) or ambiguous names (`traversal_rules`, `traversal_predicate`):** `descend` forces De
   Morgan double negatives for common exclusion rules; `traversal_rules` implies a sequence with unclear merge semantics;
   `traversal_predicate` reads as `True` = traverse rather than `True` = stop.
5. **Single policy callback returning `DESCEND | op` (Option D):** Conflates topology and algebra into one union return
   type and introduces ambiguity on whether the callback also runs on scalar leaves. Deferred in favor of Option C
   evolving to Option C+ (`RouteResolver` in the `op` slot) if heterogeneous per-field policies are needed.
6. **Full flat-map metrics redesign alternative (previously drafted and removed):** Bundles breaking flat-map return
   shapes, a split `combine_with_audit()` function, mandatory subtree cloning, silent callback sandboxing, and
   experimental `visitors` integration — unnecessary cost once Path A decision-tree metrics solve the boundary problem
   directly.
7. **Making `SHALLOW` (`MaxDepth(1)`) the global default of `combine()`:** Breaks backwards compatibility for existing
   deep merges, collapses `combine(d1, d2, op=Resolver.LAST)` into Python's built-in `d1 | d2`, corrupts config/
   namespace tree merges, and mishandles list-rooted entity payloads; exposed instead as opt-in presets
   (`StopRule.SHALLOW` and `StopRule.shallow(...)`).

## Open Questions

- [ ] **Unilateral `MISSING` metric descent over unary atoms (and empty collections):** When a `dict`/`list` matching a
  unary `stop_when` rule (e.g., `AtKey('price')`, `OfType(list)`, or `IsEmpty()`) exists on only one side, should
  unilateral metric traversal also stop at that boundary (using `matches_unilateral`) so `price` or an empty `{}` emits
  a single `'added'` / `1` entry instead of per-field leaves or zero leaves?
- [ ] **Multi-segment wildcard (`...`) in `At` / `Under`:** Should `At('a', ..., 'b')` be included in v1 or deferred
  until single-segment `ANY` proves insufficient?
- [ ] **`merge()` parity:** Should `operators.merge()` remain a minimal fixed-semantics alias, or later expose
  `stop_when`?
- [ ] **Unified `combine(..., stop_when=StopRule.SHALLOW)` vs. dedicated shallow entry point:** Should everything stay
  unified under `combine(..., stop_when=...)` (adhering to *Mode vs. Type* / functional composition), or should the
  library also expose a thin convenience alias for record-level shallow merges?
- [ ] **Empty collections inside `FlatCollection` (height $\le 1$):** Should an empty `{}` or `[]` child count as a
  trivial element (height $0$, so `{'amount': 100, 'tags': []}` satisfies `FlatCollection`), or should `FlatCollection`
  require strictly non-container scalars?
- [ ] **Empty collections in default metrics (`stop_when=None`):** Should
  `combine({}, {'a': {}}, decision_metrics=[CHANGELOG, CHANGE_COUNT])` retain current empty-container behavior
  (`{'a': {}}`, 0 leaves) unless `IsEmpty()` is passed, or emit a leaf metric entry for empty collections by default?

## Change Log

* **2026-12-24:**
    * Added inductive JSON tree taxonomy (trivial height-0 base cases, explicit Mapping vs. implicit Sequence
      addressing, empty-collection duality and metric black hole, depth vs. height symmetry).
    * Added `Under`, `IsEmpty`, `FlatCollection` (refining `ScalarList` as `OfType(list) & FlatCollection()`),
      real-world presets (`StopRule.MAPPINGS_ONLY`, `StopRule.SHALLOW`), and prefix-closed whitelist factory
      `StopRule.shallow(descend_into=...)`.
    * Documented rejection of `SHALLOW` as `combine()`'s global default and added 3 open questions covering a shallow
      convenience alias, empty children inside `FlatCollection`, and default empty-collection metrics.
* **2026-12-23:**
    * Initial Draft synthesized from [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
