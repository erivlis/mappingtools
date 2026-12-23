---
title: "EP-0006: Structural Equivalence, Canonicalization & Fingerprinting"
description: "Introduce a declarative Equivalence primitive providing exact canonical keys, deterministic structural digests, short-circuiting equality, and equivalence-aware Resolver and DecisionMetric factories."
icon: lucide/fingerprint
status: draft
---

# EP-0006: Structural Equivalence, Canonicalization & Fingerprinting

| Field | Value |
| :--- | :--- |
| **EP** | 0006 |
| **Title** | Structural Equivalence, Canonicalization & Fingerprinting |
| **Author** | Eran Rivlis & Antigravity |
| **Sponsor** | Eran Rivlis |
| **Delegate** | The MappingTools Council |
| **Status** | Draft |
| **Type** | Standards Track |
| **Created** | 2026-12-23 |
| **Updated** | 2026-12-23 |

## Abstract

This proposal introduces a zero-dependency `Equivalence` specification in a new `mappingtools.equivalence` module,
implementing the second architectural phase concluded in [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md)
and complementing [EP-0005](EP-0005-controlled-descent-combine.md). A single shared normalization pass backs three
operations: `canonicalize()` (exact immutable hashable keys with 0% collision risk), `fingerprint()` (deterministic
domain-separated `hashlib.blake2b` Merkle digests with a pluggable hasher escape hatch), and `equal()` (short-circuiting
structural comparison). Equivalence-aware `@classmethod` factories on `Resolver` and `DecisionMetric` compose directly
into `combine()`'s existing `op` and `decision_metrics` slots without adding flags to `combine()`.

## Motivation

Once [EP-0005](EP-0005-controlled-descent-combine.md) allows composite `dict` and `list` nodes to arrive at conflict
resolution as singular atoms, built-in equality and hashing primitives fail:

- **`Resolver.UNION` crashes:** `frozenset([first])` raises `TypeError: unhashable type: 'dict'` / `'list'` on
  composite atoms.
- **Rigid Python `==`:** `Resolver.STRICT` and all built-in `DecisionMetric` evaluators cannot express domain
  equivalence rules — for example, treating tag lists `['admin', 'ops']` and `['OPS', 'admin']` as equivalent sets,
  ignoring ephemeral fields like `updated_at`, normalizing Unicode (`'é'` vs. `'e\u0301'`), or unifying `1` and `1.0`
  while keeping `True` distinct from `1`.
- **Metric / resolver mismatch:** If `Resolver.strict(eq=...)` treats two atoms as identical under an equivalence
  relation, `DecisionMetric.AUDIT` and `CONFLICT_COUNT` must evaluate conflicts under that *same* equivalence relation
  or they report false conflicts.
- **Cross-run determinism:** Python's built-in `hash()` is randomized per process via `PYTHONHASHSEED`, making it unsafe
  for persistent checksums, caching, or audit logs.

## Rationale

The design factors atom comparison and hashing into two orthogonal stages:

$$\text{Atom } A \xrightarrow{\ \pi_{\text{spec}}\ \text{(Normalization / Quotient Map)}\ } \text{Canonical Form} \xrightarrow{\ H_{\text{alg}}\ \text{(Structural Digest)}\ } \text{Fingerprint}$$

- **Symmetry (Noether) & Factory Method for Specialization:** Rather than adding `case_sensitive`, `order_sensitive`, or
  `hash_alg` flags onto `combine()`, equivalence is encapsulated as a standalone value object consumed by `@classmethod`
  factories (`Resolver.strict(eq=...)`, `Resolver.union(eq=...)`, `DecisionMetric.audit(eq=...)`).
- **Dual-mode output over one shared canonicalizer:** Exposing both `canonicalize()` (exact immutable key) and
  `fingerprint()` (compact fixed-width digest) over the *same* normalization pass eliminates semantic drift between
  modes and lets `canonicalize()` serve as an exact test oracle for `fingerprint()`.
- **Consistency (Russell):**
  - **Valid equivalence relations for hashing:** `math.isclose` is non-transitive ($1.0 \sim 1.0005 \sim 1.001$ yet
    $1.0 \not\sim 1.001$), and `nan_equals_nan=False` is non-reflexive ($x \not\sim x$ contradicts deterministic
    $h(x) = h(x)$). Both are excluded from hashing/canonicalization.
  - **Numeric type separation:** Bundling `bool`-vs-`int` with `int`-vs-`float` under one `strict_types` flag forces
    users who want JSON `1 == 1.0` to also accept `True == 1`. Splitting `strict_bool` (default `True`) from
    `strict_numeric_types` (default `True`) avoids that trap.
  - **Asymmetric mapping entry binding:** Mapping entries bind key and value asymmetrically via
    $H(\text{'E'} \parallel h(k) \parallel h(v))$ so `{'a': 'b'}` never collides with `{'b': 'a'}`.
- **Efficiency (Shannon):**
  - **Short-circuiting `equal()` beats weight heuristics:** For a single pairwise comparison, hashing must traverse
    100% of both trees and run digest rounds even if the first key differs, while upfront "weight" estimation adds an
    extra pass and risks silent collision semantics above a threshold. Direct short-circuiting comparison fails fast with
    0% collision risk, dropping to $O(k)$ canonical-key matching *only* inside unordered `SET`/`MULTISET` collections.
  - **Zero-dep stdlib C default with Escape Hatch:** `hashlib.blake2b` is fast on 64-bit CPUs, deterministic across runs,
    supports native domain separation (`person=` / `digest_size=`), and ships in stdlib. A pluggable `HasherFactory`
    protocol lets callers opt into `sha256`, `xxhash` (`xxh3_128`), or `blake3` without adding core dependencies.
- **Safety (The Golem):** `Equivalence` is frozen (`@dataclass(frozen=True, slots=True)`). Cycle protection uses an
  active ancestor stack (not a global `visited` set) so shared DAG subtrees (`[x, x]`) remain valid while genuine cycles
  raise `ValueError`.
- **Sort-then-Hash over linear algebraic hashes:** For static atoms, sorting fixed-width child `bytes` digests
  (keeping duplicates for `MULTISET`, deduplicating for `SET`) is simple, cryptographically strong, and avoids both
  Wagner $k$-sum attacks on 256-bit `MSet-Add-Hash` and `TypeError: '<'` on heterogeneous Python values.

## Specification

### 1. Module Placement & Enums (`mappingtools.equivalence`)

```python
class SequenceMode(Enum):
    """Defines sequence order and multiplicity semantics."""
    ORDERED = 'ordered'
    MULTISET = 'multiset'
    SET = 'set'

class MappingOrder(Enum):
    """Defines whether mapping key insertion order participates in equivalence."""
    UNORDERED = 'unordered'
    ORDERED = 'ordered'

class KeyCollisionPolicy(Enum):
    """Handling policy when key normalization maps distinct keys to the same normalized key."""
    RAISE = 'raise'
    BAG = 'bag'

class Hasher(Protocol):
    def update(self, data: bytes, /) -> None: ...
    def digest(self) -> bytes: ...

HasherFactory: TypeAlias = Callable[[bytes], Hasher]
```

### 2. The `Equivalence` Specification

```python
@dataclass(frozen=True, slots=True)
class Equivalence:
    """Declarative, immutable specification defining structural atom equivalence."""

    sequence_mode: SequenceMode = SequenceMode.ORDERED
    mapping_order: MappingOrder = MappingOrder.UNORDERED

    # String normalization
    case_sensitive: bool = True              # False uses str.casefold(), not str.lower()
    strip_whitespace: bool = False
    collapse_whitespace: bool = False
    unicode_norm: Literal['NFC', 'NFKC'] | None = None

    # Mapping filtering & keys
    key_case_sensitive: bool = True
    key_collision_policy: KeyCollisionPolicy = KeyCollisionPolicy.RAISE
    ignore_keys: frozenset[Any] = frozenset()
    ignore_none_values: bool = False         # Applies to mapping entries only (never lists)

    # Numeric & type strictness
    strict_bool: bool = True                 # Keeps True/False distinct from int/float
    strict_numeric_types: bool = True        # False unifies 1 and 1.0 via int(v) when finite & integral
    float_precision: int | None = None       # Quantization decimal places (transitive rounding)
    canonicalize_neg_zero: bool = True       # Applied AFTER float_precision rounding
    nan_equals_nan: bool = True              # False allowed only in equal(); raises in canonicalize/fingerprint
    strict_container_types: bool = False     # False treats list/tuple or dict/OrderedDict as same kind

    # Custom domain projection
    normalizer: Callable[[Any], Any] | None = None
```

Built-in presets (class attributes initialized after definition):

- `Equivalence.STRICT`: default field values (`ORDERED`, `UNORDERED` mappings, `case_sensitive=True`,
  `strict_bool=True`, `strict_numeric_types=True`, `nan_equals_nan=True`).
- `Equivalence.JSON`: `strict_bool=True`, `strict_numeric_types=False`, `mapping_order=MappingOrder.UNORDERED`,
  `sequence_mode=SequenceMode.ORDERED`, `strict_container_types=False`.

### 3. Normalization Pipeline Rules ($\pi_{\text{spec}}$)

For every node visited during `canonicalize()`, `fingerprint()`, or `equal()`:

1. **Cycle guard:** Maintain an active ancestor stack `ancestors: set[int]`. If `id(node)` is already in `ancestors`,
   raise `ValueError('Circular reference detected during equivalence evaluation')`. Discard `id(node)` on exit so
   shared non-cyclic DAG nodes (`x = {'a': 1}; [x, x]`) succeed.
2. **Custom `normalizer` (top-down with re-entry guard):** Track normalized container/object IDs on the current call
   frame so a `normalizer` returning an object of the same shape does not recurse infinitely.
3. **Strings:** Apply `unicode_norm` $\rightarrow$ `strip_whitespace` / `collapse_whitespace` $\rightarrow$
   `.casefold()` (when `case_sensitive=False`).
4. **Numbers & booleans:**
   - Check `isinstance(value, bool)` **before** `int`. When `strict_bool=True`, tag booleans under `'bool'` (never
     `'int'`).
   - For `float`:
     - If `math.isnan(value)`: if `nan_equals_nan=False`, raise `ValueError` inside `canonicalize()`/`fingerprint()`
       (in `equal()`, return `False`); otherwise map **all** NaN bit patterns (`nan`, `-nan`, payloads) to one sentinel
       `('nan',)` / `b'N'`.
     - If finite and `float_precision is not None`, quantize via `round(value, float_precision)`.
     - If `canonicalize_neg_zero=True` and `value == 0.0`, normalize to `+0.0` **after** rounding so `-0.0001 -> -0.0
       -> +0.0`.
     - When `strict_numeric_types=False` and `value` is finite and integral (`value.is_integer()`), normalize to
       `int(value)` (avoiding `float` precision loss above $2^{53}$ and `OverflowError` on huge integers like
       $10^{400}$).
5. **Mappings (`dict` and `Mapping`):**
   - Skip entries where the normalized (or raw) key is in `ignore_keys`.
   - Skip entries where `ignore_none_values=True` and `v is None` (mappings **only** — never drop `None` from lists,
     which would shift indices).
   - Apply key normalization (`key_case_sensitive`, `unicode_norm`). If two distinct input keys normalize to the same
     key:
     - `KeyCollisionPolicy.RAISE`: raise `ValueError` (avoids insertion-order-dependent overwrite).
     - `KeyCollisionPolicy.BAG`: collect colliding normalized values into a multiset bag under that normalized key.
   - Respect `mapping_order` (`UNORDERED` vs. `ORDERED`).
6. **Sequences (`list` / `tuple`):** Tag container class name when `strict_container_types=True`; otherwise share a
   common sequence tag. Apply `sequence_mode`:
   - `ORDERED`: preserve order and multiplicity.
   - `MULTISET`: ignore order, preserve multiplicity.
   - `SET`: ignore order and deduplicate.

### 4. Core Methods

1. **`eq.canonicalize(value: Any) -> Hashable`**
   Returns an exact, immutable, hashable representation using type-tagged tuples and `frozenset`s — achieving **0%
   collision risk** without requiring a total ordering (`<`) on heterogeneous Python values:
   - Scalars: `('none',)`, `('bool', True)`, `('int', 1)`, `('float', 1.5)`, `('nan',)`, `('str', 'abc')`, etc.
   - Ordered sequence: `('seq', tuple(items))` (or container type tag if `strict_container_types=True`).
   - Set: `('set', frozenset(items))`.
   - Multiset / Bag: `('bag', frozenset(Counter(items).items()))` (note: raw `Counter` is unhashable).
   - Ordered mapping: `('odict', tuple((k, v) for k, v in entries))`.
   - Unordered mapping: `('dict', frozenset(entries))` (or `('dict_bag', ...)` when key collisions use `BAG`).
   - Note: `('str', 'ab')` vs. `('str', 'a')` prevents boundary ambiguity (`['ab', 'c'] != ['a', 'bc']`).

2. **`eq.fingerprint(value: Any, *, digest_size: int = 32, hasher: HasherFactory | None = None) -> bytes`**
   (and convenience `eq.hexdigest(...) -> str`):
   - Default hasher factory uses stdlib `hashlib.blake2b(digest_size=digest_size, person=tag)` (32 bytes / 256-bit,
     50% collision threshold $4.01 \times 10^{38}$). Custom `HasherFactory` supports `sha256`, `xxhash`, or `blake3`.
   - Every node is encoded with an explicit type tag byte and length prefix (TLV framing):
     - Scalars: $H(\text{tag} \parallel \text{len}(\text{bytes}) \parallel \text{bytes})$.
     - Ordered sequence / ordered mapping: stream child digests (for ordered mappings, asymmetric entry digest
       $h_e = H(\text{'E'} \parallel h(k) \parallel h(v))$) in order with element count $n$.
     - Unordered mapping: compute asymmetric entry digest $h_e$ for each entry, sort `bytes` digests, and hash
       $H(\text{'M'} \parallel n \parallel \text{sorted}(h_e))$.
     - `MULTISET`: sort child `bytes` digests (keeping duplicates) and hash $H(\text{'B'} \parallel n \parallel
       \text{sorted}(h_c))$.
     - `SET`: deduplicate child `bytes` digests, sort, and hash $H(\text{'S'} \parallel n' \parallel
       \text{sorted}(\text{unique}(h_c)))$.

3. **`eq.equal(left: Any, right: Any) -> bool`**
   Direct short-circuiting recursive comparison obeying the exact same normalization rules:
   - Fails fast on mismatched tags, lengths, or first differing child with zero digest/tuple allocation.
   - Supports `nan_equals_nan=False` directly (returns `False` for `NaN` vs. `NaN`).
   - Inside `SET` or `MULTISET` containers, maps elements to `canonicalize(item)` (or `fingerprint(item)` if
     unhashable edge cases arise) so matching runs in $O(k)$ rather than $O(k^2)$.

### 5. Equivalence-Aware Resolver & Metric Factories (`mappingtools.resolvers`)

Following *Factory Method for Specialization*:

1. **`AtomUnion(tuple)`:** Lightweight immutable `tuple` subclass representing the result of an equivalence-aware union
   over potentially unhashable atoms. Because `combine()` only descends into concrete `list` and `dict`, `AtomUnion`
   stays atomic across chained `reduce()` calls, and unpacking checks `isinstance(x, AtomUnion)` so user-supplied
   `tuple` atoms are never accidentally flattened.
2. **`Resolver.strict(eq: Equivalence) -> Combine[Any]`:** Returns `first` if `eq.equal(first, last)` else raises
   `ValueError`.
3. **`Resolver.union(eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Combine[AtomUnion]`:**
   Unpacks existing `AtomUnion` operands, deduplicates elements by `eq.canonicalize(item)` while retaining either the
   first or last representative encountered, and returns an `AtomUnion` (explicitly documenting commutativity trade-offs
   when $a \sim b$ with $a \neq b$).
4. **`DecisionMetric` factories:**
   - `DecisionMetric.audit(eq: Equivalence)`
   - `DecisionMetric.changelog(eq: Equivalence)`
   - `DecisionMetric.change_count(eq: Equivalence)`
   - `DecisionMetric.conflict_count(eq: Equivalence)`
   - `DecisionMetric.provenance(eq: Equivalence)`
   Each returns a `DecisionMetricOperator` using `eq.equal(...)` instead of raw type-checked `==`, so metrics and
   resolvers share one consistent notion of equivalence.

## Backwards Compatibility

This proposal is **100% backwards-compatible**:

- `mappingtools.equivalence` is a new additive module.
- All existing `Resolver` and `DecisionMetric` enum members keep their current names, types, and behavior.
- Existing `combine()` signatures require no changes (new factories plug straight into `op` and `decision_metrics`).

## How to Teach This / Documentation Plan

- **`docs/guide/equivalence.md` (new):** Explain canonicalization vs. fingerprinting, choosing `canonicalize()` vs.
  `fingerprint()` vs. `equal()`, the `strict_bool` / `strict_numeric_types` split, quantization boundary cliffs vs.
  non-transitive `isclose`, and custom `HasherFactory` escape hatches (`xxhash` / `blake3`).
- **`docs/guide/operators.md` & `docs/recipes.md`:** Add end-to-end recipes pairing `combine(..., stop_when=...)` with
  `Resolver.strict(eq=...)`, `Resolver.union(eq=...)`, and `DecisionMetric.audit(eq=...)`.
- **API Reference:** Include Google-style docstrings for `mkdocstrings`.

## Reference Implementation

```python
from collections import Counter
from typing import Any, Literal

class AtomUnion(tuple):
    """Immutable union container that combine() does not descend into."""


def _union_with_eq(eq: 'Equivalence', *, keep: Literal['first', 'last'] = 'first'):
    def resolve(first: Any, last: Any) -> AtomUnion:
        merged: dict[Any, Any] = {}
        first_items = first if isinstance(first, AtomUnion) else (first,)
        last_items = last if isinstance(last, AtomUnion) else (last,)
        for item in (*first_items, *last_items):
            key = eq.canonicalize(item)
            if key not in merged or keep == 'last':
                merged[key] = item
        return AtomUnion(merged.values())

    return resolve


def _strict_with_eq(eq: 'Equivalence'):
    def resolve(first: Any, last: Any) -> Any:
        if eq.equal(first, last):
            return first
        raise ValueError(f"Strict conflict detected at atom. Old: {first}, New: {last}")

    return resolve


def _audit_with_eq(eq: 'Equivalence'):
    def metric(t1: Any, t2: Any, resolved: Any) -> str:
        if t1 is MISSING or t2 is MISSING or eq.equal(t1, t2):
            return 'clean'
        return f"conflict: `{t1}` vs `{t2}` -> `{resolved}`"

    return metric
```

Minimum adversarial test matrix (Popper):

- `True != 1` and `False != 0` under both `Equivalence.STRICT` and `Equivalence.JSON`.
- `1 == 1.0` under `strict_numeric_types=False`, `1 != 1.0` under `strict_numeric_types=True`.
- Large integers: `2**53` vs. `2**53 + 1` stay distinct; `10**400` vs. `10**400` succeeds without `OverflowError`.
- Float quantization & negative zero: `-0.0001` rounds and canonicalizes to `+0.0` (matching `+0.0001`).
- NaN handling: `float('nan')`, `float('-nan')` match under `nan_equals_nan=True`; `nan_equals_nan=False` raises
  `ValueError` in `canonicalize()` / `fingerprint()` and returns `False` in `equal()`.
- Intra-mapping key collisions: `{'a': 1, 'A': 2}` with `key_case_sensitive=False` raises under `RAISE` and matches
  `{'A': 2, 'a': 1}` under `BAG`.
- Structural separation: `['ab', 'c'] != ['a', 'bc']`, `{'a': 'b'} != {'b': 'a'}`, `{'a': 1} != [('a', 1)]`,
  `[1, 1, 2] != [1, 2]` in `MULTISET`, `[1, 1, 2] == [2, 1]` in `SET`.
- Heterogeneous unordered collections: `[1, 'a', None]` vs. `[None, 1, 'a']` without `TypeError: '<'`.
- Cycles vs. DAGs: self-referential dict/list raises `ValueError`; shared non-cyclic `[x, x]` succeeds.
- `ignore_none_values=True`: drops `None` from dicts, retains `None` in lists (`[None, 1] != [1]`).
- Oracle invariant: for tested valid inputs, `eq.canonicalize(a) == eq.canonicalize(b)` iff
  `eq.fingerprint(a) == eq.fingerprint(b)`.
- `AtomUnion` closure: reducing three unhashable `dict`/`list` atoms with `Resolver.union(eq=...)` stays flat, and
  user `tuple` atoms are preserved intact without accidental unpacking.

## Rejected Ideas

1. **Equivalence/hashing flags directly on `combine()`:** Bloat and signature sprawl violating Symmetry and Composition;
   `Equivalence` composes cleanly via `op` and `decision_metrics`.
2. **`math.isclose` inside hashing / canonicalization:** Non-transitive relation; impossible to hash consistently.
   Quantized rounding (`float_precision`) is transitive and explicit.
3. **`zlib.crc32` / `adler32` and built-in `hash()`:** 32-bit CRC reaches 50% collision at ~77,162 atoms; built-in
   `hash()` varies across runs due to `PYTHONHASHSEED`.
4. **256-bit `MSet-Add-Hash` and XOR multiset combining:** 256-bit modular sums are vulnerable to Wagner $k$-sum attacks
   on chosen inputs, and XOR cancels duplicate elements ($x \oplus x = 0$). Sort-then-Hash over child `bytes` digests is
   simpler and stronger for static atoms.
5. **Upfront weight heuristic inside `equal()`:** Adds traversal overhead and introduces probabilistic collision cliffs
   on single pairwise comparisons, where short-circuiting direct comparison dominates.
6. **Raw `collections.Counter` as a canonical key:** `Counter` inherits from `dict` and is unhashable; use
   `('bag', frozenset(Counter(items).items()))`.
7. **Single `strict_types` boolean:** Conflates `bool`-vs-`int` with `int`-vs-`float`; split into `strict_bool` and
   `strict_numeric_types`.

## Open Questions

- [ ] **`Resolver.union(eq=...)` container type:** Confirm `AtomUnion(tuple)` vs. a dedicated immutable set-like class
  (e.g., implementing `Collection` / `repr` formatting) for ergonomics and JSON-serialization clarity.
- [ ] **Default `fingerprint()` digest size:** Default to `32` bytes (256-bit, matching `sha256` strength) or `16` bytes
  (128-bit, half the footprint with $2.17 \times 10^{19}$ birthday threshold)?
- [ ] **Unilateral container cloning:** Decide whether opt-in cloning of unmodified subtrees returned from `combine()`
  belongs in a follow-up `operators.combine()` option or remains caller-controlled.

## Change Log

* **2026-12-23:**
    * Initial Draft synthesized from [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
