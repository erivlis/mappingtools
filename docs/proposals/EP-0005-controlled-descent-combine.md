---
title: "EP-0005: Controlled Descent & Decision-Tree Metrics for combine()"
description: "Add composable stop_when boundary predicates, parentless PathContext, and decision-tree boundary metrics to operators.combine()."
icon: lucide/git-branch
status: implemented
---

# EP-0005: Controlled Descent & Decision-Tree Metrics for `combine()`

| Field | Value |
| :--- | :--- |
| **EP** | 0005 |
| **Title** | Controlled Descent & Decision-Tree Metrics for combine() |
| **Author** | Eran Rivlis & Antigravity |
| **Sponsor** | Eran Rivlis |
| **Delegate** | The MappingTools Council |
| **Status** | Implemented |
| **Type** | Standards Track |
| **Created** | 2026-12-23 |
| **Updated** | 2026-12-25 |

## Abstract

This proposal adds controlled recursive descent and decision-tree boundary metrics to `mappingtools.operators.combine()`,
implementing the first architectural phase concluded in [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md)
and refined following the 8-member MappingTools Council review. Callers pass an optional keyword-only
`stop_when: StopPredicate | None = None` predicate receiving matching `dict`/`list` pairs `(t1, t2)` and a frozen,
parentless `PathContext(lineage)` coordinate to halt recursion at chosen nodes and resolve them as singular atoms.
All built-in v1 rules and presets live as frozen, slotted factories and constants on `StopRule` inside a
backwards-compatible `mappingtools.traversal` package, while decision metrics are reframed from mirroring the *output
data tree* to mirroring the *decision tree* — fixing conflict erasure on container-returning resolutions and
`Resolver.MARK` nullification without a breaking flat-map redesign.

## Motivation

Today, `mappingtools.operators.combine()` conflates **representation** ("is this value a concrete `dict` or `list`?")
with **semantics** ("should this subtree be merged recursively, or treated as an indivisible Value Object?"). In real
JSON-like payloads, that conflation produces corrupted merges:

- **Value Objects (`dict`):** `{'amount': 100, 'currency': 'USD'}` combined with `{'amount': 90, 'currency': 'EUR'}`
  should resolve wholesale when treated as an atomic price, rather than creating partial field-wise hybrids when keys
  differ (e.g., `{'lat': 32.08, 'lon': 34.78}` vs. `{'lat': 40.71, 'lon': -74.00, 'alt': 10}`).
- **Discriminated Unions (`dict`):** `{'type': 'circle', 'r': 5}` combined with `{'type': 'rect', 'w': 3, 'h': 4}`
  currently merges incompatible variant fields into `{'type': 'rect', 'r': 5, 'w': 3, 'h': 4}`.
- **Whole-Value Sequences (`list`):** Coordinates `[x, y, z]` or roles `['admin', 'ops']` combined with `['viewer']`
  currently zip positionally into `['viewer', 'ops']`, destroying set/tuple semantics.
- **Bilateral Empty-Collection Reset Duality (`{}` / `[]`):** Empty collections are always descended into as zero-child
  Monoid identities ($\emptyset$), never as terminal clear values — so `combine({'tags': ['admin']}, {'tags': []},
  op=Resolver.LAST)` returns `['admin']`, and `combine({'tags': []}, {'tags': ['admin']}, op=Resolver.FIRST)` also
  returns `['admin']`. *(Note: unilateral empty containers such as `combine({}, {'a': {}}, decision_metrics=...)`
  remain outside the scope of strictly binary `stop_when`; see Rationale and Open Questions.)*

Meanwhile, existing container-returning conflict handling inside `_combine()` (`src/mappingtools/operators.py`) breaks
decision metrics:

- When a conflict resolves to a `dict` or `list` (e.g., `{'a': {'b': 1}}` vs. `{'a': 2}` under `Resolver.FIRST`),
  `_combine()` calls `DecisionMetric.calculate(resolved, side, ...)`, which walks the winning container's leaves
  against `MISSING` and reports `'clean'` / `0` — silently erasing the structural conflict from `AUDIT` and
  `CONFLICT_COUNT`.
- `Resolver.MARK` returns a newly constructed `dict` (`{'__conflict__': (first, last)}`), which hits
  `nullified_result()` and turns `AUDIT` and `CONFLICT_COUNT` into `{'__conflict__': None}` even for scalar conflicts.

Stopping descent at composite `dict`/`list` atoms would trigger that exact erasure path for every atomic node unless
metrics respect atom and conflict boundaries.

## Rationale

This design reflects the synthesis of [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md) and the full
8-member MappingTools Council review (Noether, Popper, Shannon, The Golem, Feynman, Russell, The Steward, and The
Explorer):

- **Symmetry (Noether) & Minimal Representation (Shannon):** *Topology* (where recursion stops, via `stop_when`) is
  separated cleanly from *algebra* (how conflicts resolve, via `op`) and *observation* (how decisions are measured, via
  `decision_metrics`). Reframing nested metrics around the **decision tree** restores one invariant: every conflict
  resolution emits exactly one metric entry where the resolver executed.
- **Namespace Cohesion (The Steward & Shannon):** Every sibling primitive in `mappingtools` anchors constructors on a
  single cohesive class or enum (`Lens.*`, `Resolver.*`, `DecisionMetric.*`, `Aggregation.*`, and `Equivalence.*` in
  [EP-0006](EP-0006-structural-equivalence-and-fingerprinting.md)). Promoting `src/mappingtools/traversal.py` to a
  backwards-compatible `src/mappingtools/traversal/` package (`modes.py`, `context.py`, `rules.py`, `__init__.py`) and
  anchoring all rule factories/constants on `StopRule` shrinks new public exports from 16 to 5 (`CombineContainer` in
  `mappingtools.typing`, plus `PathContext`, `StopPredicate`, `ANY`, and `StopRule` in `mappingtools.traversal`).
- **Clarity (Feynman):** Negative polarity (`stop_when`, where `True` means *stop descending and call `op`*) matches how
  callers state boundaries (`StopRule.at_key('tags') | StopRule.from_depth(2)`), avoids De Morgan double negatives, and
  avoids the polarity ambiguity of `traversal_predicate`. Renaming `MaxDepth(d)` to **`StopRule.from_depth(d)`** turns a
  config-looking name into a truthful node predicate with zero off-by-one ambiguity (`from_depth(1)` means
  `ctx.depth >= 1`).
- **Efficiency (Shannon):** When `stop_when is None` or `stop_when is StopRule.DEEP`, `_combine()` skips context tracking
  entirely. A `needs_context: bool` hint on `StopRule` (`False` for Axis 1/3/4 rules) avoids **all** `PathContext`
  allocations for `StopRule.MAPPINGS_ONLY`, `StopRule.EMPTY`, `StopRule.has_keys(...)`, and `StopRule.diff_key(...)`.
  Even when `needs_context` is `True`, `ctx.child(...)` executes **only** when both child values are matching
  containers (skipping 75–95% scalar leaves).
- **Safety (The Golem):** `PathContext` is frozen and parentless (no parent-container memory leaks). All `StopRule`
  nodes are frozen and slotted (thread-safe presets, no mutable singletons), `ANY` preserves identity across
  `copy`/`deepcopy`/`pickle`, and `|`/`&`/`~` compile to flat AST nodes (no nested closure-stack `RecursionError`).
- **Consistency (Russell) — Strictly Binary `StopPredicate`:** A proposed `is_unary` / `matches_unilateral` projection
  onto unilateral `MISSING` branches was **formally rejected**:
  - `StopRule.EMPTY & StopRule.has_keys('a')` is identically `False` ($\bot$) on any single dict, yet evaluates to
    `True` ($\top$) on `({}, {'a': 1})`.
  - Negation (`~`) flips existential (`OR`) and universal (`AND`) binary lifting quantifiers, so a single unary bool
    cannot represent both.
  - Built-in rules would behave differently on unilateral branches from extensionally identical plain lambdas.
- **Honest Monoid Associativity Scope (Feynman, Popper, Explorer):** Associativity holds **only** for pure Axis 2
  (path/depth) rules and exact structural-type rules (`StopRule.of_type(dict)` / `StopRule.of_type(list)`) paired with an
  associative `op`. **All content-dependent rules (Axes 3 & 4) and Axis 1 subtype rules break associativity** and obey
  left-fold patch semantics (`op=Resolver.LAST`):
  - **`StopRule.diff_key('type')`:** $A = \{\text{'type'}: \text{'circle'}, \text{'r'}: 5, \text{'color'}: \text{'red'}\}$,
    $B = \{\text{'type'}: \text{'rect'}, \text{'w'}: 3\}$, $C = \{\text{'type'}: \text{'circle'}, \text{'r'}: 10\}$
    $\implies ((A \oplus B) \oplus C) = C$ (`'color'` lost), whereas $(A \oplus (B \oplus C)) = \{\text{'type'}:
    \text{'circle'}, \text{'r'}: 10, \text{'color'}: \text{'red'}\}$.
  - **`StopRule.EMPTY`:** $A = \{\text{'a'}: 1\}$, $B = \{\}$, $C = \{\text{'c'}: 3\}$
    $\implies ((A \oplus B) \oplus C) = \{\text{'c'}: 3\}$, whereas $(A \oplus (B \oplus C)) = \{\text{'a'}: 1,
    \text{'c'}: 3\}$.
  - **`StopRule.has_keys('k')`:** $A = \{\text{'a'}: 1\}$, $B = \{\text{'k'}: 2\}$, $C = \{\text{'c'}: 3\}$
    $\implies ((A \oplus B) \oplus C) = \{\text{'c'}: 3\}$, whereas $(A \oplus (B \oplus C)) = \{\text{'a'}: 1,
    \text{'c'}: 3\}$.
  - **`StopRule.of_type(SubDict)`:** $A = \{\text{'a'}: 1\}$, $B = \text{SubDict}(b=2)$, $C = \{\text{'c'}: 3\}$
    $\implies ((A \oplus B) \oplus C) = \{\text{'c'}: 3\}$, whereas $(A \oplus (B \oplus C)) = \{\text{'a'}: 1,
    \text{'c'}: 3\}$.
- **Parentless `PathContext` & Pure `Lens`:** [EP-0003](EP-0003-context-aware-traversal.md)'s `TraversalContext`
  assumes one unary `parent`, which is ill-typed for binary `combine()` (two parents). `PathContext(lineage)` generalizes
  symmetrically to unary, binary, and N-ary ops (EP-0003 can compose `path: PathContext`). `Lens` stays a pure
  single-focus optic obeying the Lens Laws; `_PathRule` borrows `/` for vertical path composition without altering
  `Lens`.
- **Option C now, Option C+ seam later (Explorer):** Starting with a boolean `stop_when` and uniform `op` keeps v1 lean.
  Structuring `_combine()` around a `track_context` flag and guarding Axis 3/4 built-in rules against non-containers
  leaves a clean seam for a future context-aware `RouteResolver` in `op` reusing the same `StopRule`s.
- **Why Path A supersedes the flat-map metrics redesign alternative:** Reframing nested metric trees to stop at
  decision boundaries fixes container-conflict erasure and `Resolver.MARK` nullification while preserving `combine()`'s
  signature and nested ergonomics — avoiding breaking flat-map schemas, mandatory subtree cloning, silent callback
  sandboxing, and experimental `visitors` coupling.

### Inductive JSON Tree Taxonomy & Real-World Regimes

Modeling JSON trees inductively clarifies why `combine()` exposes three regimes instead of one rigid policy:

- **Trivial base cases (height $0$):** Scalar, empty mapping (`{}`), or empty sequence (`[]`).
- **Non-trivial nodes (height $\ge 1$):** Non-empty collections split by addressing flavor:
  - **Mappings (explicit addressing, `k -> v`):** Elements align by key identity, so descending is usually right —
    stopping for coupled Value Objects, disjoint variants, or explicit empty resets.
  - **Sequences (implicit addressing, `0, 1, ...`):** Positional zipping assumes index `i` identifies the same entity
    on both sides — valid for fixed-slot vectors or aligned series, rarely valid for tags, roles, or entity arrays.
- **Three real-world traversal regimes:**
  1. **Deep Structural (`StopRule.DEEP` / `stop_when=None`):** Current default; descends into every `dict` and `list`.
  2. **Mapping-Only (`StopRule.MAPPINGS_ONLY`):** `StopRule.of_type(list)`; descends into `dict`s and treats `list`s as
     atomic. *(Captures RFC 7396's **container-descent semantics** only — not RFC 7396 `null`-key deletion.)*
  3. **Shallow / Entity Record (`StopRule.SHALLOW`):** `StopRule.from_depth(1)`; descends into the root collection only
     and treats all child collections as atomic.

## Specification

### 1. Prerequisite & Module/Package Placement

**Phase 0 prerequisite:** Build on `fix/combine-baseline-bugs` (fixes `dict` key insertion order, both-sides-`MISSING`,
non-`list` `Iterable` support for `decision_metrics` in `operators.py`, container identity-before-equality ordering,
and `_is_same_value()` exact `bool`/`int` checks in `resolvers.py`).

| Symbol | Module / Package | Purpose |
| :--- | :--- | :--- |
| `CombineContainer` | `mappingtools.typing` | `dict[Any, Any] | list[Any]` (avoids shadowing `collections.abc.Container` and `TraversalMode`'s wider protocol scope) |
| `TraversalMode`, `TraversalModeRegistry`, `traversal_mode` | `mappingtools.traversal` (`modes.py`) | Existing unary dispatch exports (unchanged, backwards-compatible) |
| `PathContext` | `mappingtools.traversal` (`context.py`) | Immutable, parentless coordinate descriptor |
| `ANY` | `mappingtools.traversal` (`rules.py`) | Copy- and pickle-safe single-segment wildcard singleton |
| `StopPredicate` | `mappingtools.traversal` (`rules.py`) | Strictly binary boundary protocol |
| `StopRule` | `mappingtools.traversal` (`rules.py`) | Frozen, slotted AST rule base + factories & preset constants |
| `combine(..., *, stop_when=None)` | `mappingtools.operators` | Keyword-only stopping hook and Path A decision-tree metrics |

`src/mappingtools/traversal.py` is promoted to `src/mappingtools/traversal/` with `__init__.py` re-exporting all 7
symbols, preserving existing `from mappingtools.traversal import TraversalModeRegistry` imports. Zero runtime
dependencies are added.

### 2. `PathContext` & `ANY`

```python
@dataclass(frozen=True, slots=True)
class PathContext:
    """Immutable logical/output coordinate from the root to the current node."""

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
        """Lazily build a Lens focusing from the root to this subscriptable lineage."""
        from mappingtools.optics.lens import Lens

        if not self.lineage:
            return Lens(lambda s: s, lambda _s, v: v)
        return Lens.path(*self.lineage)
```

Key contract details:

- `PathContext.lineage` represents the **logical/output coordinate** (preserving future keyed-list alignment seams).
- Because `key` is `None` both at the root (`lineage == ()`) and under a literal `None` dict key (`lineage == (None,)`),
  code distinguishing absence from `None` **must** check `ctx.depth > 0` (not `ctx.key is not None`).
- `.lens` targets subscriptable containers (`dict`/`list`); EP-0003 `TraversalContext` may compose `path: PathContext`
  rather than redefining coordinate fields.
- `ANY` is implemented as a single-member `Enum` (`_Wildcard.ANY`) so `pat is ANY` remains `True` across `copy`,
  `deepcopy`, and `pickle`.

### 3. `StopPredicate` Protocol, Fast Paths & Safety Contract

```python
CombineContainer: TypeAlias = dict[Any, Any] | list[Any]

class StopPredicate(Protocol):
    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        """Return True to halt recursive descent and resolve (t1, t2) as an atom."""
        ...
```

Contract invariants:

1. **Strictly binary invocation domain:** Called **only** when both `t1` and `t2` are matching concrete containers —
   `(dict, dict)` or `(list, list)`. Never called on `MISSING`, scalars, or mismatched container types (`dict` vs.
   `list`).
2. **Root evaluation:** Evaluated at the root (`ctx.lineage == ()`, `ctx.depth == 0`) when both inputs are matching
   containers.
3. **Zero-overhead fast paths:**
   - When `stop_when is None or stop_when is StopRule.DEEP`, `_combine()` skips both `stop_when` calls and `PathContext`
     allocation entirely.
   - `track_context = getattr(stop_when, 'needs_context', True)`. When `False`, `_combine()` passes a shared constant
     `_ROOT_CTX = PathContext()` with zero per-node context allocations.
   - Even when `track_context` is `True`, `ctx.child(...)` is invoked **only** when descending into matching child
     containers — never for scalar leaves or unilateral `MISSING` children.
4. **Eager validation:** `combine()` validates `stop_when is None or callable(stop_when)` eagerly at entry, raising
   `TypeError` even if inputs are `MISSING`, scalars, or mismatched containers.
5. **Mutability, aliasing & exception contract:**
   - `combine()` returns **live input container references** (no defensive `deepcopy`) on unilateral branches and
     stopped composite atoms. Callers requiring output-to-input mutation isolation should copy in `op` (e.g.,
     `lambda _a, b: deepcopy(b)`).
   - `stop_when` and `op` **must not mutate** `t1` or `t2` in place (mutating `t1` in `op` corrupts decision metrics
     because metrics run after `op(t1, t2)` against live `t1`/`t2`).
   - Exceptions raised by `stop_when` propagate **fail-fast** (no silent sandboxing).
   - `combine()` and `DecisionMetric` assume finite acyclic trees within Python's recursion limit. `from_depth(d)`
     bounds **binary descent only** — not unilateral metric walks or equality/stringification inside stopped atoms.
   - Concrete `dict`/`list` scope: `dict` subclasses (`defaultdict`, `OrderedDict`, `Counter`, `MeteredDict`) enter the
     `dict` branch and normalize to plain `dict` unless halted via `StopRule.of_type(...)`. Non-`dict`/non-`list`
     containers (`MappingProxyType`, `UserDict`, `tuple`, `set`, `frozenset`) are already atomic leaves.

### 4. Cohesive `StopRule` Algebra (Frozen, Slotted AST Nodes)

`StopRule` is a slotted base class implementing `StopPredicate`. Calling `StopRule(predicate)` wraps any plain
`(t1, t2, ctx) -> bool` callable (`needs_context = True` by default, validated eagerly with `TypeError`). All rule
subclasses are frozen, slotted dataclasses overriding `__call__` directly (no `super().__init__(self._matches)` reference
cycles) with readable `__repr__()`:

- `r1 | r2` (`__or__`, `__ror__`): flattened `_AnyOf(tuple[StopRule, ...])` (plain `for` loop, short-circuiting).
- `r1 & r2` (`__and__`, `__rand__`): flattened `_AllOf(tuple[StopRule, ...])` (plain `for` loop, short-circuiting).
- `~r` (`__invert__`): `_Not(rule)` with double-negation collapse (`~~r` returns `r`).
- Non-callable operands to `|` / `&` return `NotImplemented` (fail-fast `TypeError`).
- `needs_context` propagates via `any(...)` on `_AnyOf`/`_AllOf` and directly on `_Not`.

!!! warning "Precedence & Negation Caveats"
    - **Python precedence (`~` > `/` > `&` > `|`):** Always parenthesize `~(StopRule.at('a') / 'b')`; writing
      `~StopRule.at('a') / 'b'` parses as `(~StopRule.at('a')) / 'b'` and raises `TypeError`.
    - **Standalone `~r` root-stop trap:** Because `stop_when` runs at `depth == 0`, negating almost any rule (e.g.,
      `~StopRule.at_key('config')` or `~StopRule.EMPTY`) returns `True` at the root and stops the entire merge.
    - **Container-type leakage under `~`:** Negating a `dict`-only rule (`~StopRule.has_keys('a')`) also returns `True`
      on every `(list, list)`.

#### Built-in v1 Factories & Constants on `StopRule`

| Axis | Factory / Constant | Matching `(t1, t2)` | `needs_context` | Behavior & Validation |
| :--- | :--- | :--- | :--- | :--- |
| **Preset** | `StopRule.DEEP` | Identity (`False`) | `False` | Fast-path identity constant; never stops. |
| **Preset** | `StopRule.MAPPINGS_ONLY` | `Either` (`list`) | `False` | `StopRule.of_type(list)`. Descends `dict`s; stops `list`s (RFC 7396 container-descent only, not `null` deletion). |
| **Preset** | `StopRule.SHALLOW` | `Path only` | `True` | `StopRule.from_depth(1)`. Descends root only; all child collections atomic. |
| **1. Type** | `StopRule.of_type(*types)` | `Either` | `False` | Stops if `isinstance(t1, types)` or `isinstance(t2, types)`; skips `t2` check when `type(t1) is type(t2)`. Rejects empty `*types` (`ValueError`) and non-types (`TypeError`). |
| **2. Path** | `StopRule.at(*segments)` | `Path only` | `True` | Exact lineage match; supports `ANY` and `/` chaining (`__truediv__` rejects `StopRule` operands with `TypeError`). Uses type-safe `bool`/`int` equality. Zero segments matches root only. |
| **2. Path** | `StopRule.under(*segments)` | `Path only` | `True` | Inclusive prefix match (`len(lineage) >= len(segments)`) sharing `_PathRule` with `at()`. **Note:** standalone `under('meta')` behaves identically to `at('meta')`; use it in `&` intersections (e.g., `under('meta') & of_type(list)`). |
| **2. Path** | `StopRule.at_key(*keys)` | `Path only` | `True` | OR over hashable keys (int keys also match list indices). Guards root via `ctx.depth > 0` so `at_key(None)` matches dict key `None`. Uses `(key, isinstance(key, bool))` lookup to avoid `True == 1` aliasing. Rejects empty `*keys` (`ValueError`). |
| **2. Depth** | `StopRule.from_depth(depth)` | `Path only` | `True` | Stops when `ctx.depth >= depth`. Rejects `bool`, non-`int`, or `depth < 0` eagerly (`ValueError`/`TypeError`). |
| **3. Shape** | `StopRule.has_keys(*keys)` | `Either` (`dict`) | `False` | Stops if either `dict` contains all `keys` (`frozenset <= d.keys()`). Rejects empty `*keys` (`ValueError`) and unhashable keys. Scalar-safe (`False` on non-`dict`). **Caveat:** partial patch `{'amount': 90}` against `{'amount': 100, 'currency': 'USD'}` stops and drops `'currency'` under `LAST`. |
| **3. Shape** | `StopRule.EMPTY` | `Either` | `False` | Stops if either `dict`/`list` is empty (scalar-safe: `0`, `''`, `False`, `None` return `False`). **Caveat:** stops at root if either root is `{}`/`[]`; pair with `StopRule.from_depth(1) & StopRule.EMPTY` to keep root `{}` as Monoid identity. |
| **4. Relational** | `StopRule.diff_key(key)` | `Relational` (`dict`) | `False` | Stops if `key` is on only one side, or both sides differ (`v1 is v2` $\rightarrow$ equal; else `isinstance(v1, bool) != isinstance(v2, bool) or v1 != v2`, blocking `True == 1` while allowing `StrEnum`/`str` and `1`/`1.0`). Uses 2 `dict.get(key, MISSING)` lookups. Rejects unhashable `key`. |

Depth reference for `StopRule.from_depth(d)` and `StopRule.SHALLOW`:

```text
{'user': {'profile': {'name': 'Alice'}}}
 ^        ^           ^
 depth 0  depth 1     depth 2
 (root)   'user'      'profile'

from_depth(0) -> stops at root (merges nothing)
from_depth(1) -> merges root keys; stops at 'user' (= StopRule.SHALLOW)
from_depth(2) -> merges root and 'user'; stops at 'profile'
```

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

*(Note: `decision_metrics` accepts any non-`str`/`bytes` `Iterable` per the Phase 0 prerequisite fix.)*

### 6. Execution Flow & Decision-Tree Metrics (Path A)

Inside `_combine(t1, t2, op, metric_ops, collect, stop_when, track_context, ctx)`:

1. **Both-sides-`MISSING` and unilateral short-circuit** remain first (unchanged from Phase 0 baseline).
2. **Matching container check:** Before descending into `(dict, dict)` or `(list, list)`, evaluate:
   `if stop_when is not None and stop_when(t1, t2, ctx):`
   If `True`, skip recursion and jump to step 3. Otherwise descend, computing `ctx.child(k)` (or `ctx.child(i)` via
   `enumerate` on lists) **only** when `track_context` is `True` and both children are matching containers; otherwise
   pass `ctx` directly.
3. **Conflict / atom resolution:** Call `resolved = op(t1, t2)`.
   - If `resolved is MISSING`, return `(MISSING, dict.fromkeys(metric_ops, MISSING))` when `collect` else `MISSING`.
   - **Remove the `isinstance(resolved, (dict, list))` re-entry / `nullified_result()` block.** When `collect` is `True`,
     evaluate every `metric_op(t1, t2, resolved)` directly once at the conflict or atom boundary.
   - Stopping at `price` (`{'amount': 100, 'currency': 'USD'}` vs. `{'amount': 90, 'currency': 'EUR'}`) yields
     `metrics['CONFLICT_COUNT']['price'] == 1` and a conflict string in `metrics['AUDIT']['price']`.
   - `Resolver.MARK` on scalar conflict `(1, 99)` yields `combined == {'a': {'__conflict__': (1, 99)}}`,
     `metrics['AUDIT']['a'] == "conflict: `1` vs `99` -> `{'__conflict__': (1, 99)}`"` and
     `metrics['CONFLICT_COUNT']['a'] == 1` (instead of `{'__conflict__': None}`).
4. **Identity-first `_provenance_metric` (`src/mappingtools/resolvers.py`):** Check `resolved is t1` (returning `0`) and
   `resolved is t2` (returning `1`) before `_is_same_value(...)` so `Resolver.LAST` returning `t2` on equal-valued
   containers (`{'type': True}` vs. `{'type': 1}`) accurately reports provenance `1` instead of `0`.

## Future Extensions (Deferred to v1.1+)

The following items are intentionally deferred from v1 to keep the initial implementation lean and cleanly scoped:

1. **`StopRule.FLAT` / `StopRule.SCALAR_LISTS`:** Height $\le 1$ stopping rules. When added, restrict elements to
   strictly non-`(dict, list)` scalars (never treating `{}`/`[]` as scalars, avoiding height-1/2 sibling-loss cliffs
   and `[{}]` misnomers), and document the $O(|t_1| + |t_2|)$ per-node scan cost vs. $O(1)$ `MAPPINGS_ONLY` plus
   depth-0 root-stopping behavior.
2. **Prefix-closed shallow whitelist factory (`StopRule.descend_only(...)`):** Expresses shallow DTO merges with
   explicit deep path opt-ins using a dedicated path-selector type (never inverting `StopRule` polarity) compiled to a
   segment/`ANY` prefix trie ($O(1)$ depth-1 sibling rejection), explicitly documenting wildcard prefix leakage on
   siblings lacking the target key.
3. **`StopRule.from_registry(registry)`:** Deferred until `combine()` aligns with `TraversalModeRegistry` beyond
   concrete `dict`/`list` (avoiding silently ignoring `MAPPING`/`ITERABLE`/`CLASS` registrations). Before introducing it,
   fix the pre-existing TOCTOU `KeyError` race in `TraversalModeRegistry.resolve()` (`traversal.py:139–140`) and
   snapshot `LEAF` types at construction.
4. **Single-pass unilateral metric optimization:** Separate benchmarked `perf:` PR reducing input-tree walks across
   $K$ metrics from $O(K \cdot N)$ to $O(N)$ (output construction remains $\Theta(K \cdot N)$) while preserving
   `DecisionMetric._calculate` parity and short-circuiting empty `decision_metrics=[]`.
5. **Keyed / identity-based list alignment:** Orthogonal future alignment seam (`align_by`) for arrays of records
   (`[{"id": 1, ...}]`).

## Backwards Compatibility

- **`stop_when=None` without `decision_metrics`:** 100% backwards-compatible; behavior and fast path are unchanged.
- **`stop_when=None` with `decision_metrics` (intentional pre-1.0 correction):** Shifts from output-tree shape
  mirroring to **decision-tree mirroring** even when `stop_when=None`.
  - Three tests in `tests/operators/test_combine_with_metrics.py` (lines 109–160: `test_combine_mismatched_structures`,
    `test_combine_resolved_container_t2`, `test_combine_resolved_container_new`) intentionally update to assert boundary
    decisions (`{'a': 0}`, `{'a': 1}`, `{'a': None}`) rather than mirrored winning-container leaves.
  - Downstream callers relying on `flatten(combined).keys() == flatten(metrics[M]).keys()`, lockstep nested indexing
    (`metrics['PROVENANCE']['a']['b']`), or custom metric callbacks assuming scalar arguments must adapt to container
    values at structural-conflict boundaries.
- **`DecisionMetric.nullify()` & `DecisionMetric.of()`:** `DecisionMetric.nullify()` remains public (not silently
  deleted; optionally deprecated later). `DecisionMetric.of()` / `calculate()` remain unchanged, with docstrings updated
  from "conflict leaves" to "decision boundaries".
- **`Resolver.VOID`:** Dict keys dropped by `VOID` remain omitted from nested metrics; list slots retain `MISSING`;
  root `VOID` returns `(MISSING, {name: MISSING})`.
- **Phase 1 (pre-[EP-0006](EP-0006-structural-equivalence-and-fingerprinting.md)) resolver & metric caveats:**
  - `Resolver.UNION` raises `TypeError: unhashable type` on stopped `dict`/`list` atoms until `Resolver.union(eq=...)`
    lands in [EP-0006](EP-0006-structural-equivalence-and-fingerprinting.md).
  - `AUDIT`, `CONFLICT_COUNT`, `CHANGELOG`, and `CHANGE_COUNT` still use Python container `==` on stopped containers
    (e.g., `{'type': True} == {'type': 1}` evaluates `True`, reporting `'clean'` / `0` even when `diff_key('type')`
    stopped); `Equivalence`-aware metric factories in [EP-0006](EP-0006-structural-equivalence-and-fingerprinting.md)
    resolve this cleanly.
  - `Resolver.MARK` produces a plain `dict` (`{'__conflict__': (t1, t2)}`), so folding a 3rd tree holding a `dict` at
    that same key via `reduce()` will descend into the conflict marker.
- **`mappingtools` is pre-1.0 (`0.19.0`, Beta):** Document these metric boundary corrections clearly in `CHANGELOG.md`.

## How to Teach This / Documentation Plan

1. **Progressive "Start Here" ladder in `docs/guide/operators.md`:** Introduce (1) Presets (`DEEP`, `MAPPINGS_ONLY`,
   `SHALLOW`) $\rightarrow$ (2) Path/Depth (`at`, `under`, `at_key`, `from_depth`) $\rightarrow$ (3) Shape/Relational
   (`has_keys`, `EMPTY`, `diff_key`) $\rightarrow$ (4) Custom `StopPredicate` callables.
2. **Depth-0/1/2 ASCII diagram:** Reuse the depth diagram from Section 4 alongside `StopRule.SHALLOW` and
   `StopRule.from_depth(d)`.
3. **Side-by-side Output Tree vs. Decision Metric Tree example:** Show an atomic `dict` conflict (`combined['price']`
   is a `dict` while `metrics['CONFLICT_COUNT']['price'] == 1`), `Resolver.MARK` metrics, and an explicit
   `Resolver.VOID` invisibility callout.
4. **"Common Pitfalls" callout:** Document `~Rule` root-stop and `~` > `/` precedence, Axes 3/4 and subtype
   non-associativity, `Either` vs. `Relational` matching, `StopRule.EMPTY` at root vs. `from_depth(1) & EMPTY`,
   `has_keys`/`diff_key` partial-patch trade-offs, live container reference aliasing, and pre-EP-0006 `UNION`/`==`
   limits.
5. **`docs/concepts.md` & `docs/recipes.md`:** Clarify the exact associativity boundary (Axis 2 + exact container types
   only) and add a practical recipe combining `MAPPINGS_ONLY`, `has_keys`, and `diff_key`.
6. **API Reference:** Google-style docstrings across `mappingtools.traversal` (`modes.py`, `context.py`, `rules.py`).

## Reference Implementation

```python
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, ClassVar, Protocol, TypeAlias

from mappingtools.traversal.modes import _require_class_type
from mappingtools.typing import MISSING

CombineContainer: TypeAlias = dict[Any, Any] | list[Any]


class _Wildcard(Enum):
    ANY = 'ANY'


ANY = _Wildcard.ANY


def _segment_eq(left: Any, right: Any) -> bool:
    if left is right:
        return True
    if isinstance(left, bool) is not isinstance(right, bool):
        return False
    return bool(left == right)


def _require_hashable(value: Any, *, caller: str) -> Any:
    try:
        hash(value)
    except TypeError as exc:
        raise TypeError(f"{caller} requires hashable keys; got {type(value).__name__}") from exc
    return value


@dataclass(frozen=True, slots=True)
class PathContext:
    """Immutable logical/output coordinate from the root to the current node."""

    lineage: tuple[Any, ...] = ()

    @property
    def depth(self) -> int:
        return len(self.lineage)

    @property
    def key(self) -> Any | None:
        return self.lineage[-1] if self.lineage else None

    def child(self, segment: Any) -> 'PathContext':
        return PathContext((*self.lineage, segment))

    @property
    def lens(self) -> Any:
        from mappingtools.optics.lens import Lens

        if not self.lineage:
            return Lens(lambda s: s, lambda _s, v: v)
        return Lens.path(*self.lineage)


class StopPredicate(Protocol):
    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        """Return True to halt recursive descent and resolve (t1, t2) as an atom."""
        ...


class StopRule:
    """Frozen, composable boolean predicate implementing StopPredicate."""

    __slots__ = ()
    needs_context: ClassVar[bool] = True

    DEEP: 'StopRule'
    MAPPINGS_ONLY: 'StopRule'
    SHALLOW: 'StopRule'
    EMPTY: 'StopRule'

    def __new__(cls, *args: Any, **kwargs: Any) -> 'StopRule':
        if cls is StopRule:
            return super().__new__(_PredicateRule)
        return super().__new__(cls)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        raise NotImplementedError

    def _coerce(self, other: Any) -> 'StopRule | None':
        if isinstance(other, StopRule):
            return other
        if callable(other):
            return _PredicateRule(other)
        return None

    def __or__(self, other: Any) -> 'StopRule':
        rule = self._coerce(other)
        if rule is None:
            return NotImplemented
        left = self.rules if isinstance(self, _AnyOf) else (self,)
        right = rule.rules if isinstance(rule, _AnyOf) else (rule,)
        return _AnyOf((*left, *right))

    def __ror__(self, other: Any) -> 'StopRule':
        rule = self._coerce(other)
        return NotImplemented if rule is None else rule.__or__(self)

    def __and__(self, other: Any) -> 'StopRule':
        rule = self._coerce(other)
        if rule is None:
            return NotImplemented
        left = self.rules if isinstance(self, _AllOf) else (self,)
        right = rule.rules if isinstance(rule, _AllOf) else (rule,)
        return _AllOf((*left, *right))

    def __rand__(self, other: Any) -> 'StopRule':
        rule = self._coerce(other)
        return NotImplemented if rule is None else rule.__and__(self)

    def __invert__(self) -> 'StopRule':
        if isinstance(self, _Not):
            return self.rule
        return _Not(self)

    @staticmethod
    def of_type(*types: type) -> 'StopRule':
        if not types:
            raise ValueError('StopRule.of_type() requires at least one type.')
        validated = tuple(_require_class_type(t, caller='StopRule.of_type()') for t in types)
        return _OfType(validated)

    @staticmethod
    def at(*segments: Any) -> '_PathRule':
        return _PathRule(segments, include_descendants=False)

    @staticmethod
    def under(*segments: Any) -> '_PathRule':
        return _PathRule(segments, include_descendants=True)

    @staticmethod
    def at_key(*keys: Any) -> 'StopRule':
        if not keys:
            raise ValueError('StopRule.at_key() requires at least one key.')
        pairs = frozenset((_require_hashable(k, caller='StopRule.at_key()'), isinstance(k, bool)) for k in keys)
        return _AtKey(pairs)

    @staticmethod
    def from_depth(depth: int) -> 'StopRule':
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise TypeError(f"StopRule.from_depth() requires an int (not bool), got {type(depth).__name__}")
        if depth < 0:
            raise ValueError(f"StopRule.from_depth() requires a non-negative int, got {depth}")
        return _FromDepth(depth)

    @staticmethod
    def has_keys(*keys: Any) -> 'StopRule':
        if not keys:
            raise ValueError('StopRule.has_keys() requires at least one key.')
        return _HasKeys(frozenset(_require_hashable(k, caller='StopRule.has_keys()') for k in keys))

    @staticmethod
    def diff_key(key: Any) -> 'StopRule':
        return _DiffKey(_require_hashable(key, caller='StopRule.diff_key()'))


@dataclass(frozen=True, slots=True)
class _PredicateRule(StopRule):
    predicate: Callable[[CombineContainer, CombineContainer, PathContext], bool]
    needs_context: bool = True

    def __post_init__(self) -> None:
        if not callable(self.predicate):
            raise TypeError(f"StopRule predicate must be callable, got {type(self.predicate).__name__}")

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        return bool(self.predicate(t1, t2, ctx))


@dataclass(frozen=True, slots=True)
class _AnyOf(StopRule):
    rules: tuple[StopRule, ...]

    @property
    def needs_context(self) -> bool:
        return any(r.needs_context for r in self.rules)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        for rule in self.rules:
            if rule(t1, t2, ctx):
                return True
        return False


@dataclass(frozen=True, slots=True)
class _AllOf(StopRule):
    rules: tuple[StopRule, ...]

    @property
    def needs_context(self) -> bool:
        return any(r.needs_context for r in self.rules)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        for rule in self.rules:
            if not rule(t1, t2, ctx):
                return False
        return True


@dataclass(frozen=True, slots=True)
class _Not(StopRule):
    rule: StopRule

    @property
    def needs_context(self) -> bool:
        return self.rule.needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        return not self.rule(t1, t2, ctx)


@dataclass(frozen=True, slots=True)
class _Deep(StopRule):
    needs_context: ClassVar[bool] = False

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, _ctx: PathContext) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class _Empty(StopRule):
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        return (isinstance(t1, (dict, list)) and not t1) or (isinstance(t2, (dict, list)) and not t2)


@dataclass(frozen=True, slots=True)
class _OfType(StopRule):
    types: tuple[type, ...]
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        if isinstance(t1, self.types):
            return True
        return type(t1) is not type(t2) and isinstance(t2, self.types)


@dataclass(frozen=True, slots=True)
class _PathRule(StopRule):
    segments: tuple[Any, ...]
    include_descendants: bool
    needs_context: ClassVar[bool] = True

    def __truediv__(self, segment: Any) -> '_PathRule':
        if isinstance(segment, StopRule):
            raise TypeError('Cannot append a StopRule as a path segment; pass a key, index, or ANY.')
        return _PathRule((*self.segments, segment), include_descendants=self.include_descendants)

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        lineage = ctx.lineage
        if self.include_descendants:
            if len(lineage) < len(self.segments):
                return False
        elif len(lineage) != len(self.segments):
            return False
        for pat, actual in zip(self.segments, lineage, strict=False):
            if pat is not ANY and not _segment_eq(pat, actual):
                return False
        return True


@dataclass(frozen=True, slots=True)
class _AtKey(StopRule):
    key_pairs: frozenset[tuple[Any, bool]]
    needs_context: ClassVar[bool] = True

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        return ctx.depth > 0 and (ctx.key, isinstance(ctx.key, bool)) in self.key_pairs


@dataclass(frozen=True, slots=True)
class _FromDepth(StopRule):
    depth: int
    needs_context: ClassVar[bool] = True

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        return ctx.depth >= self.depth


@dataclass(frozen=True, slots=True)
class _HasKeys(StopRule):
    keys: frozenset[Any]
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        return (isinstance(t1, dict) and self.keys <= t1.keys()) or (
            isinstance(t2, dict) and self.keys <= t2.keys()
        )


@dataclass(frozen=True, slots=True)
class _DiffKey(StopRule):
    key: Any
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        if not (isinstance(t1, dict) and isinstance(t2, dict)):
            return False
        v1 = t1.get(self.key, MISSING)
        v2 = t2.get(self.key, MISSING)
        if v1 is MISSING and v2 is MISSING:
            return False
        if v1 is MISSING or v2 is MISSING:
            return True
        if v1 is v2:
            return False
        return isinstance(v1, bool) != isinstance(v2, bool) or bool(v1 != v2)


StopRule.DEEP = _Deep()
StopRule.MAPPINGS_ONLY = StopRule.of_type(list)
StopRule.SHALLOW = StopRule.from_depth(1)
StopRule.EMPTY = _Empty()
```

Minimum adversarial testing matrix for implementation:

- **Presets & factories:** `DEEP`, `MAPPINGS_ONLY`, `SHALLOW`, `EMPTY`, `of_type`, `at` (exact + `ANY` + `/` chaining + 0-arg root match), `under` (inclusive + `&` intersection), `at_key`, `from_depth` (`0`, `1`, `2`), `has_keys` (partial-patch & non-`dict`), `diff_key` (missing on one side, differing values, same-object `NaN`, `StrEnum` vs. `str`, `1` vs. `1.0`, `True` vs. `1`).
- **Path-segment traps:** `at('items', False)` does NOT match index `0`; `at_key(True)` does NOT match index `1`; `at_key(None)` matches `{None: ...}` at depth $\ge 1$ and NOT root `()`; `copy.deepcopy(StopRule.at('users') / ANY / 'address')` still matches.
- **Combinators & precedence:** `|`, `&`, `~`, `~~r is r`, `my_fn | StopRule.of_type(list)` (`__ror__`/`__rand__`), flat `_AnyOf` folding 1,000 rules without `RecursionError`, `~(StopRule.at('a') / 'b')` vs. `~StopRule.at('a') / 'b'` (`TypeError`), `~Rule` root-stop behavior, `StopRule.at('a') / StopRule.at('b')` (`TypeError`).
- **Eager validation:** Non-callable `stop_when` on scalar/missing inputs, short-circuited invalid `StopRule.of_type(list) | 'bad'`, empty `of_type()`/`at_key()`/`has_keys()`, unhashable keys, `from_depth(-1)` / `from_depth(True)`.
- **Scalar-safety:** Calling `EMPTY`, `has_keys`, and `diff_key` directly on scalars (`0`, `''`, `False`, `None`, `42`) returns `False` without crashing.
- **Decision-tree metrics & resolvers:** Atomic `dict`/`list` conflicts report `CONFLICT_COUNT == 1` and conflict `AUDIT`; `Resolver.MARK` preserves metrics (and test identical atomic containers); `_provenance_metric` reports `1` for `Resolver.LAST` on `{'type': True}` vs. `{'type': 1}`; `Resolver.VOID` at dict key, list element, and root; live container reference aliasing documented/asserted; `dict` subclass (`OrderedDict` / `defaultdict`) descent vs. `of_type(...)`.
- **Non-associativity regression tests:** `diff_key`, `EMPTY`, `has_keys`, and `of_type(SubDict)` all verified non-associative; pure Axis 2 rules and `of_type(list)` verified associative.
- **Immutability & fast-path benchmarks:** Attempting attribute mutation on `StopRule.SHALLOW` / `PathContext` raises `AttributeError`/`FrozenInstanceError`; benchmark `stop_when=None`, `DEEP`, and `MAPPINGS_ONLY` (`needs_context=False`) against baseline `combine()`.

## Rejected Ideas

1. **Data-side wrapper (`Atom(x)`):** Pollutes JSON payloads, requires wrap/unwrap passes, and cannot express Axis 4
   relational rules (`t1['type'] != t2['type']`).
2. **`TraversalModeRegistry`-only dispatch ([EP-0002](EP-0002-transformer-traversal-modes.md)):** Dispatches solely on
   Python `type`; cannot distinguish heterogeneous plain JSON `dict`s and `list`s (Axes 2, 3, and 4).
3. **Expanding `Lens` into a stopping operator:** `Lens` stores opaque `(getter, setter)` closures and must satisfy the
   single-focus Lens Laws. Wildcards, depth caps, shape checks, and binary predicates do not fit `Lens`.
4. **Positive polarity (`descend`) or ambiguous names (`traversal_rules`, `traversal_predicate`, `MaxDepth`):** `descend`
   forces De Morgan double negatives; `traversal_rules` implies a sequence with unclear merge semantics;
   `traversal_predicate` reads as `True` = traverse; `MaxDepth(1)` reads as a config limit with off-by-one ambiguity
   (replaced by `StopRule.from_depth(1)`).
5. **Single policy callback returning `DESCEND | op` (Option D):** Conflates topology and algebra into one union return
   type. Deferred in favor of Option C evolving to Option C+ (`RouteResolver` in the `op` slot) reusing `StopRule`s.
6. **Full flat-map metrics redesign alternative (previously drafted and removed):** Bundles breaking flat-map return
   shapes, a split `combine_with_audit()` function, mandatory subtree cloning, silent callback sandboxing, and
   experimental `visitors` integration — unnecessary once Path A decision-tree metrics solve the boundary problem.
7. **Making `StopRule.SHALLOW` (`from_depth(1)`) the global default of `combine()`:** Breaks backwards compatibility for
   deep merges, collapses `combine(d1, d2, op=Resolver.LAST)` into `d1 | d2`, corrupts config/namespace merges, and
   mishandles list-rooted payloads.
8. **`is_unary` / `matches_unilateral` projection onto unilateral `MISSING` branches:** Algebraically unsound under
   Boolean combinators (`EMPTY & has_keys('a')` is $\bot$ unary yet $\top$ binary; `~` flips $\exists \leftrightarrow
   \forall$) and breaks extensionality against plain callables.

## Open Questions

All initial open questions were resolved by the 8-member MappingTools Council review:

- [x] **Unilateral `MISSING` metric descent (`is_unary`):** **Resolved — Dropped from v1.** `StopPredicate` stays
  strictly binary across all rules and plain callables.
- [x] **Multi-segment wildcard (`...`) in `at` / `under`:** **Resolved — Deferred.** Single-segment `ANY` plus
  `under()`/`at_key()` cover v1 without backtracking complexity.
- [x] **`merge()` parity:** **Resolved — Keep `merge()` untouched.** `merge()` remains a strictly associative Monoid;
  controlled descent belongs solely on `combine()`.
- [x] **Dedicated shallow entry point vs. unified `combine()`:** **Resolved — Stay unified under
  `combine(..., stop_when=StopRule.SHALLOW)`.** Follows *Mode vs. Type* and avoids duplicating `@overload`s.
- [x] **Empty collections inside `FlatCollection`:** **Resolved — Deferred to v1.1+.** When added, elements must be
  strictly non-`(dict, list)` scalars (never `{}`/`[]`).
- [x] **Empty collections in default metrics (`stop_when=None`):** **Resolved — Retain current behavior.** Keep `{}`/`[]`
  leaf-less under `stop_when=None`; bilateral empty-collection resets opt in via `StopRule.EMPTY`.

## Change Log

* **2026-12-25:**
    * Implemented on branch `feat/controlled-descent-combine`: promoted `traversal.py` to `traversal/` (`modes.py`,
      `context.py`, `rules.py`), added `CombineContainer` to `mappingtools.typing`, wired `stop_when` and decision-tree
      boundary metrics into `operators.combine()`, updated `_provenance_metric` to identity-first and
      `_change_count_metric` for unilateral `t2 is MISSING`, updated boundary-metric tests, and added the adversarial
      test matrix.
    * Promoted `Accepted` → `Implemented`.
    * Incorporated full 8-member MappingTools Council review and Architect decisions:
      * Promoted `traversal.py` design to a backwards-compatible `traversal/` package (`modes.py`, `context.py`,
        `rules.py`) and consolidated rule builders/constants onto `StopRule.*`; renamed `Container` $\rightarrow$
        `CombineContainer` (`mappingtools.typing`) and `MaxDepth` $\rightarrow$ `StopRule.from_depth`.
      * Deferred `FlatCollection`, `ScalarList`, `StopRule.shallow(descend_into=...)`, `FromRegistry`, and the
        unilateral single-pass metric rewrite to *Future Extensions (v1.1+)*; removed `is_unary` / `matches_unilateral`
        as algebraically unsound.
      * Fixed Monoid associativity scope (Axes 3 & 4 and Axis 1 subtypes are non-associative), `IsEmpty()` root/unilateral
        wording, `ANY` copy/pickle safety, frozen/slotted AST combinators with `__ror__`/`__rand__`, `bool`/`int` path
        safety, `ctx.depth > 0` for `at_key(None)`, eager validation, `needs_context` fast paths, scalar-safe rule
        guards, identity-first `_provenance_metric`, mutability/aliasing/containment contracts, `DecisionMetric.nullify()`
        disposition, and pre-EP-0006 limitations.
      * Resolved all 6 Open Questions and expanded Documentation Plan & Testing Matrix.
    * Promoted `Draft` → `Review` → `Accepted` following the 8-member MappingTools Council review and Architect sign-off.
* **2026-12-24:**
    * Added inductive JSON tree taxonomy (trivial height-0 base cases, explicit Mapping vs. implicit Sequence
      addressing, empty-collection duality, depth vs. height symmetry), presets, and initial open questions.
* **2026-12-23:**
    * Initial Draft synthesized from [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
