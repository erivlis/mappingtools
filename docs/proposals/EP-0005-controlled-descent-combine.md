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
| **Updated** | 2026-12-23 |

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

## Specification

### 1. Module Placement

| Symbol | Module | Purpose |
| :--- | :--- | :--- |
| `PathContext` | `mappingtools.traversal` | Immutable, parentless coordinate descriptor |
| `Container`, `StopPredicate` | `mappingtools.traversal` | Typed protocol for binary descent boundaries |
| `ANY`, `StopRule` | `mappingtools.traversal` | Composable boundary rule base class and wildcard sentinel |
| `OfType`, `FromRegistry` | `mappingtools.traversal` | Axis 1 (type-based) rules |
| `At`, `AtKey`, `MaxDepth` | `mappingtools.traversal` | Axis 2 (path/depth) rules |
| `HasKeys`, `ScalarList` | `mappingtools.traversal` | Axis 3 (shape/content) rules |
| `DiffKey` | `mappingtools.traversal` | Axis 4 (relational/binary) rule |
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
| **2. Path / Depth** | `AtKey(*keys)` | Stops whenever `ctx.key in keys` at any depth (never matches root where `ctx.key is None`). |
| **2. Path / Depth** | `MaxDepth(depth)` | Stops when `ctx.depth >= depth`. |
| **3. Shape / Content** | `HasKeys(*keys)` | Stops when both are `dict`s and either contains all specified keys (Value Object shape detection). |
| **3. Shape / Content** | `ScalarList()` | Stops when both are `list`s whose elements are all non-container scalars (not `dict` or `list`). |
| **4. Relational** | `DiffKey(key)` | Stops when both are `dict`s and `key` is present with unequal values (or present on only one side), handling discriminated unions. |

Rules that inspect only one node (Axes 1–3) also expose `is_unary = True` and a helper
`matches_unilateral(node: Container, ctx: PathContext) -> bool` so downstream unilateral metric traversal can opt in
cleanly (see Open Questions).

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

- **Axis 1–4 rules:** `OfType`, `FromRegistry`, `At` (exact + `ANY` + `/` chaining), `AtKey`, `MaxDepth`, `HasKeys`,
  `ScalarList`, `DiffKey` (missing discriminator on one side vs. differing values vs. `True`/`1` types).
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

## Open Questions

- [ ] **Unilateral `MISSING` metric descent over unary atoms:** When a `dict`/`list` matching a unary `stop_when` rule
  (e.g., `AtKey('price')` or `OfType(list)`) exists on only one side, should unilateral metric traversal also stop at
  that boundary (using `matches_unilateral`) so `price` emits a single `'added'` / `1` entry instead of per-field
  leaves?
- [ ] **Multi-segment wildcard (`...`) in `At`:** Should `At('a', ..., 'b')` be included in v1 or deferred until single-
  segment `ANY` proves insufficient?
- [ ] **`merge()` parity:** Should `operators.merge()` remain a minimal fixed-semantics alias, or later expose
  `stop_when`?

## Change Log

* **2026-12-23:**
    * Initial Draft synthesized from [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
