---
icon: lucide/git-merge
---

# EXP-0001: Controlled Combine & Atom Equivalence

| Field           | Value                                                 |
|:----------------|:------------------------------------------------------|
| **EXP**         | 0001                                                  |
| **Title**       | Controlled Combine & Atom Equivalence                 |
| **Author**      | Eran Rivlis & Antigravity                             |
| **Status**      | Concluded                                             |
| **Type**        | Architectural & Research Exploration                  |
| **Created**     | 2026-12-21                                            |
| **Updated**     | 2026-12-23                                            |
| **Related EPs** | References EP-002, EP-003, EP-004; Produces [EP-0005](../../proposals/EP-0005-controlled-descent-combine.md), [EP-0006](../../proposals/EP-0006-structural-equivalence-and-fingerprinting.md) |

---

## 1. Abstract & Context

`mappingtools.operators.combine()` currently traverses two JSON-like trees recursively and applies a binary conflict
operator (`op`) at leaf collisions. Three connected questions motivated this exploration:

1. **Empirical verification:** Confirm exactly what `combine()` traverses today, and document every exception,
   asymmetry, and edge case.
2. **Controlled descent:** Understand how to stop recursion at selected composite nodes (`dict` or `list`) so an
   operation treats a struct-like or array-like subtree as a singular entity ("atom").
3. **Hashing, checksumming, and atom equivalence:** Investigate structural hashing and canonicalization approaches that
   let callers control what equivalence means for an atom (e.g., order-sensitive vs. order-insensitive, multiset vs. set,
   case-sensitive vs. case-insensitive, type strictness, numeric normalization).

### Confirmed Scope Boundaries

- **Primary driver (a):** Schema- and entity-aware merging — preventing partial merges inside atomic Value Objects
  (e.g., `Money`, `GeoPoint`), discriminated unions, and whole-value lists (e.g., tags, coordinates).
- **Secondary driver (b):** Semantic diffing and equivalence-aware conflict checks (`STRICT`, `AUDIT`, `UNION`) over
  composite JSON nodes.
- **Target engine:** `mappingtools.operators.combine()` only. The untracked experimental `mappingtools.visitors` module
  is explicitly out of scope.
- **List semantics:** Whole-list atomicity only for now. Keyed/identity-based list alignment (matching records inside a
  list by an `"id"` field rather than by index) is deferred as future work.

---

## 2. Exploration & Options Analysis

### 2.1 Empirical Audit of `mappingtools.operators.combine()`

Inspection of `src/mappingtools/operators.py` (lines 30–160) and `src/mappingtools/resolvers.py` shows that `_combine()`
evaluates four branches in strict order for every node pair `(t1, t2)`:

1. **Unilateral `MISSING` short-circuit (`operators.py:45-48`):** If either side is `MISSING`, return the other side
   directly without invoking `op` (not even `Resolver.FAIL` or `Resolver.VOID`).
2. **Concrete `dict` descent (`operators.py:51-64`):** Only when *both* values satisfy `isinstance(..., dict)`. Takes
   the union of keys and recurses on `(t1.get(k, MISSING), t2.get(k, MISSING))`.
3. **Concrete `list` descent (`operators.py:67-79`):** Only when *both* values satisfy `isinstance(..., list)`. Pairs
   elements positionally via `itertools.zip_longest(t1, t2, fillvalue=MISSING)` and recurses by index.
4. **Conflict / leaf resolution (`operators.py:82-104`):** Every other pair — two scalars, mismatched container types
   (`dict` vs. `list`), container vs. scalar, or non-`dict`/non-`list` containers — calls `op(t1, t2)` as a single atom.

#### Verified Exceptions, Asymmetries & Edge Cases

1. **Concrete `dict` and `list` only (not "dict-like" / "array-like"):**
   `MappingProxyType`, `ChainMap`, `UserDict`, `tuple`, `set`, `frozenset`, `deque`, and generators are **not**
   traversed; they are already treated as atomic leaves by `combine()`. Existing tests in
   `tests/operators/test_combine.py` rely on this behavior for `LogicalResolver.AND`/`OR`/`XOR` on `set`, `Resolver.ALL`
   on `tuple`, and `Resolver.UNION` on `frozenset`.
2. **Key-order destruction (`operators.py:54`):**
   `all_keys = set(t1.keys()) | set(t2.keys())` discards Python dict insertion order via `set` hashing.
3. **`MISSING` asymmetry (`operators.py:58` vs. `74`):**
   Returning `MISSING` (e.g., via `Resolver.VOID`) **drops the key** inside a `dict`, but **appends the literal
   `MISSING` sentinel** inside a `list` to preserve index offsets. Additionally, a dict entry whose stored value is
   literally `MISSING` is indistinguishable from an absent key because of `t1.get(k, MISSING)`.
4. **Shared mutable reference aliasing and subclass erasure:**
   On unilateral branches (`t1 is MISSING` / `t2 is MISSING`) and container-winning conflicts, `_combine()` returns the
   live input container reference without copying — mutating the output mutates the input. Conversely, descending into
   both sides constructs plain `dict` / `list` instances, erasing subclasses such as `defaultdict` or `OrderedDict`.
5. **No cycle detection or recursion fallback:**
   `operators.combine()` is purely recursive; cyclic references or trees deeper than Python's recursion limit raise
   `RecursionError`.
6. **Overlap vs. value inequality:**
   `op(t1, t2)` is called whenever both sides reach branch 4, even when `t1 == t2` (`Resolver.FAIL` raises on identical
   overlapping leaves, and `NumericResolver.SUM` doubles them). Yet `DecisionMetric.AUDIT` and `CONFLICT_COUNT` check
   `t1 == t2` and report `"clean"` / `0`.
7. **Equality traps and metric bugs in `resolvers.py` and `operators.py`:**
   - **Boolean/integer confusion:** `Resolver.STRICT` (`resolvers.py:85-89`), `_audit_metric`, `_change_metric`,
     `_conflict_count_metric`, and `_change_count_metric` (`resolvers.py:230-234`) rely on raw `==` without type checks
     (unlike `_provenance_metric` at `resolvers.py:245`), so `True` vs. `1` and `False` vs. `0` pass `STRICT` and log
     `"clean"` / `0` / `"unchanged"`.
   - **`NaN` handling:** `float('nan') == float('nan')` is `False`, so identical `NaN` leaves always appear conflicting.
   - **Silent no-op on non-`list` metrics (`operators.py:152`):** Checking `isinstance(decision_metrics, list)` causes
     passing a `tuple`, `set`, or generator to silently return `(combined, {})`.
   - **Container-returning conflict bugs (`operators.py:87-96`) & both-sides-`MISSING` (`operators.py:45-48`):**
     - *Metric erasure:* When a conflict resolves to a `dict` or `list` (e.g., `{"a": {"b": 1}}` vs. `{"a": 2}` with
       `Resolver.FIRST`), `_combine()` delegates to `DecisionMetric.calculate(resolved, side, ...)`, which evaluates
       inner leaves against `MISSING` and reports `"clean"` — erasing the structural conflict from `AUDIT` and
       `CONFLICT_COUNT`.
     - *`Resolver.MARK` nullification:* `_mark_resolver` (`resolvers.py:55-57`) returns a brand-new `dict`
       (`{'__conflict__': (first, last)}`), which hits `nullified_result()` and turns `AUDIT`/`CONFLICT_COUNT` into
       `{'__conflict__': None}` even on scalar conflicts.
     - *Identity vs. deep-equality check order:* `if resolved is t1 or resolved == t1:` runs before
       `elif resolved is t2:`, causing an unnecessary $O(\text{subtree})$ deep `==` scan under `Resolver.LAST` and
       misreporting `PROVENANCE = 0` when `t1 == t2` (e.g., `{'b': 1}` vs. `{'b': 1.0}`).
     - *Both-sides-`MISSING`:* Calling `combine(MISSING, MISSING, decision_metrics=[...])` enters `t1 is MISSING`
       (`operators.py:45-46`) and evaluates `metric_results(MISSING, 1)`, misreporting `PROVENANCE = 1`,
       `CHANGELOG = "added"`, and `CHANGE_COUNT = 1`.

!!! warning "Pre-existing metric conflict erasure"
    Because container-returning conflicts are re-entered by `DecisionMetric.calculate()`, stopping descent at an atomic
    `dict` or `list` today would silently wipe out conflict reporting unless atom boundaries are respected by metrics.

---

### 2.2 Controlled Descent: Treating Composite Nodes as Singular Atoms

`combine()` currently conflates **representation** ("is this a `dict` or `list`?") with **semantics** ("is this a
branch to merge recursively, or a singular Value Object?"). In real JSON payloads:

- **Value objects (`dict`):** `{"amount": 100, "currency": "USD"}` or `{"lat": 32.08, "lon": 34.78}` — field-wise
  merging creates invalid hybrid records.
- **Discriminated unions (`dict`):** `{"type": "circle", "r": 5}` vs. `{"type": "rect", "w": 3, "h": 4}` — descending
  merges incompatible variants.
- **Whole sequences (`list`):** coordinates `[x, y, z]` or roles `["admin", "ops"]` vs. `["viewer"]` — positional
  zipping yields `["viewer", "ops"]`, which is rarely intended.

#### The Four Axes of Atomicity

`TraversalModeRegistry` (EP-002) dispatches strictly by Python `type`. That can mark custom classes or globally freeze
*every* `list`, but plain JSON payloads represent every struct as `dict` and every array as `list`. Complete descent
control spans four orthogonal axes:

| Axis                     | Decision Depends On                      | Example                                                                      |
|:-------------------------|:-----------------------------------------|:-----------------------------------------------------------------------------|
| **1. Type**              | `type(t1), type(t2)`                     | Treat all `list`s or custom `GeoPoint` instances as atomic                   |
| **2. Path / Depth**      | `ctx.lineage`, `ctx.key`, `ctx.depth`    | Stop at `depth == 2`, key `"tags"`, or `("users", *, "address")`             |
| **3. Shape / Content**   | Properties of `t1` or `t2` individually  | Stop if `{"amount", "currency"} <= d.keys()`, or if a list holds only scalars |
| **4. Relational (Binary)** | `(t1, t2)` evaluated **together**      | Stop if `t1.get("type") != t2.get("type")` or `t1.get("id") != t2.get("id")`  |

Axis 4 distinguishes binary `combine()` from unary `Transformer`: whether two subtrees should be merged recursively can
depend on whether they represent the same entity or union variant.

#### Architectural Options

| Option                                      | Mechanism                                                              | Pros                                                                                       | Cons                                                                                |
|:--------------------------------------------|:-----------------------------------------------------------------------|:-------------------------------------------------------------------------------------------|:------------------------------------------------------------------------------------|
| **A. Data-side wrapper (`Atom(x)`)**        | Wrap atomic subtrees in input data prior to calling `combine()`        | Works without changing traversal dispatch                                                  | Pollutes input schema; needs wrap/unwrap passes; cannot express Axis 4 rules        |
| **B. Type registry only (EP-002)**          | Reuse `TraversalModeRegistry` inside `combine()`                       | Fast MRO cache; reuses existing primitive                                                  | Cannot distinguish heterogeneous plain JSON `dict` / `list` (Axes 2, 3, 4)          |
| **C. External boundary predicate (`stop_when`)** | Optional `(t1, t2, ctx) -> bool` callable + combinators (`/`, `&`, `\|`, `~`) | Keeps JSON pure; unifies all 4 axes (can wrap a registry); zero overhead when `None` | Requires lightweight path tracking when active |
| **D. Policy dispatch (`DESCEND \| op`)** | Boundary callable returns either `DESCEND` or a scoped local resolver | Handles mixed policies (e.g., `"tags"` union, `"geo"` last-wins) in one pass | Higher cognitive load; blurs *topology* (where to stop) and *algebra* (how to merge) |

#### Boundary Contract, Polarity & Composition

- **Polarity (`stop_when`):** Negative polarity (`True` = stop descending and invoke `op(t1, t2)`) aligns with how
  callers express boundaries (`stop_when=AtKey('tags') | MaxDepth(2)`), avoids De Morgan double negatives
  (`~AtKey('tags') & ~MaxDepth(2)`), and eliminates the polarity/plurality ambiguity of names like `traversal_rules` or
  `traversal_predicate`.
- **Typed `Protocol` & parentless `PathContext`:**
  ```python
  Container: TypeAlias = dict[Any, Any] | list[Any]

  class StopPredicate(Protocol):
      def __call__(self, t1: Container, t2: Container, ctx: PathContext) -> bool:
          """Return True to stop descending and resolve (t1, t2) as an atom."""
          ...
  ```
  `stop_when` is invoked only on matching traversable container pairs (`dict`/`dict` or `list`/`list`, never `MISSING`,
  scalars, or mismatched container types). EP-003's `TraversalContext(key, parent, lineage, depth)` cannot be reused
  verbatim because it assumes a single unary `parent`, whereas binary `combine()` has two. A frozen, parentless
  `PathContext(lineage)` (with computed `depth`, `key`, and lazy `.lens`) works symmetrically across unary, binary, and
  N-ary ops and avoids EP-003's `parent` reference-leak hazard.
- **`Lens` vs. rule combinator boundary:** `Lens` remains a pure single-focus optic obeying the Lens Laws (opaque
  `(getter, setter)` closures cannot represent wildcards like `users[*].address`, depth caps, shapes, or relational
  checks). Composable stopping rules borrow `/` for vertical path composition (`At('users') / ANY / 'address'`) and pair
  it with `&`, `|`, and `~` for horizontal Boolean composition across all four axes — all implementing `StopPredicate`
  so plain lambdas and combinators share one parameter.
- **Option C $\rightarrow$ Option C+ evolution:** Strict Option C cannot apply heterogeneous per-field policies in a
  single pass (e.g., unioning `'tags'` while last-wins-replacing `'coords'`, since a context-blind `op(t1, t2)` sees two
  lists in both cases). Starting with Option C keeps topology and algebra strictly separated; later, a context-aware
  `RouteResolver` in the `op` slot (Option C+) can reuse the exact same `StopPredicate` rules with zero throwaway
  design.
- **Axis 4 breaks Monoid associativity:** Unlike `docs/concepts.md`'s Monoid claim for `combine()`, relational stopping
  rules are not associative. Counterexample (`stop_when=DiffKey('type')`, `op=Resolver.LAST`): for
  $A =$ `{'type': 'circle', 'r': 5, 'color': 'red'}`, $B =$ `{'type': 'rect', 'w': 3}`,
  $C =$ `{'type': 'circle', 'r': 10}`:
  - $((A \oplus B) \oplus C) = C$ (`'color'` lost because $A \oplus B$ stops and returns $B$), whereas
  - $(A \oplus (B \oplus C)) = A \oplus C =$ `{'type': 'circle', 'r': 10, 'color': 'red'}` (descends).
  Relational boundaries are therefore valid for left-fold patch semantics, not parallel/associative reductions.
- **Unilateral `MISSING` asymmetry under `stop_when`:** Axes 1–3 are unary (meaningful on a single surviving subtree),
  whereas Axis 4 is strictly binary (meaningless when one side is `MISSING`). Because `combine()` short-circuits
  unilateral branches before container inspection, how unilateral metric descent treats atomic nodes (e.g., `'price'`
  present only in `t2`) must be specified explicitly in the Controlled Combine EP.

#### Downstream Cracks Exposed by Composite Atoms

When a `dict` or `list` reaches conflict resolution as an atom, several existing components break:

- `Resolver.UNION` calls `frozenset([first])`, raising `TypeError: unhashable type: 'dict'` / `'list'`. Moreover, an
  equivalence-aware `Resolver.union(eq=...)` must settle three design questions:
  1. *Return type & `reduce()` closure:* unhashable atoms cannot live in `frozenset`; returning a `list` causes a
     subsequent `combine()` step to descend into it, while returning a `tuple` risks nesting/unpacking collisions when
     atoms are already `tuple`s.
  2. *Representative selection:* when $a \sim b$ with $a \neq b$ (e.g., `'Alice'` vs. `'alice'`), choosing first, last,
     or canonical form affects commutativity.
  3. *Keyed deduplication:* deduplicating via `canonical_key(x)` while returning original values (`{key: x}`) differs
     materially from existing `Resolver.UNION`.
- `NumericResolver.SUM` uses `operator.add`, which silently concatenates two lists and raises `TypeError` on dicts.
- `Resolver.STRICT` relies on rigid Python `==`, with no way to tune order, case, or key sensitivity.
- EP-004 nested metric trees mirror the output container shape and erase conflicts when `op(t1, t2)` returns a `dict`
  or `list`.

---

### 2.3 Structural Hashing, Checksumming & Controlled Atom Equivalence

#### Core Factorization: Canonicalization vs. Hashing

A hash function (`blake2b`, `sha256`, `crc32`) only mixes bytes or integers — it knows nothing about letter casing,
dictionary key order, or numeric precision. A clean design separates two orthogonal stages:

$$\text{Atom } A \xrightarrow{\ \pi_{\text{spec}}\ \text{(Canonicalization / Quotient Map)}\ } \text{Canonical Form} \xrightarrow{\ H_{\text{alg}}\ \text{(Structural / Algebraic Digest)}\ } \text{Fingerprint}$$

- **$\pi_{\text{spec}}$** defines the mathematical equivalence relation: $A \sim B \iff \pi(A) = \pi(B)$.
- **$H_{\text{alg}}$** maps the canonical form to a compact, deterministic, hashable digest (or Merkle fingerprint) so
  unhashable `dict`/`list` atoms work cleanly in `set`s, `dict`s, `Resolver.UNION`, $O(n)$ multiset matching, and
  potential subtree short-circuiting.

All structural hashes require **type-domain separation** (tagging every node with kind and arity/length) so distinct
structures never collide (e.g., `["ab", "c"] ≠ ["a", "bc"]`, `{"a": 1} ≠ [("a", 1)]`, `True ≠ 1 ≠ "1"`).

#### Order-Sensitive Structural Algorithms

- **Canonical TLV serialization + stream hash:** Feed type tag, length, and recursively encoded children in order into a
  single streaming hasher (zero-dependency framing; or standardized formats such as RFC 8785 JCS / RFC 8949
  Deterministic CBOR when external interoperability matters).
- **Bottom-up Merkle tree hash:** Define $h(\text{leaf}) = H(\text{tag} \parallel \text{canonical\_bytes}(v))$ and
  $h(\text{ordered\_list}) = H(\text{'L'} \parallel h(c_0) \parallel h(c_1) \parallel \dots)$. Composes naturally with
  nested unordered containers and supports memoization/pruning.
- **Polynomial rolling hash:** $\sum h(c_i) B^i \bmod P$. Fast non-cryptographic combiner for incremental sequence
  checks, but carries higher collision risk at 64-bit widths.

#### Order-Insensitive Structural Algorithms (Dicts, Sets, Multisets)

| Algorithm                                                                         | Time           | Preserves Multiplicity (`[1,1,2]` vs `[1,2]`)?            | Incremental / Homomorphic? | Notes & Gotchas                                                                                |
|:----------------------------------------------------------------------------------|:---------------|:----------------------------------------------------------|:---------------------------|:-----------------------------------------------------------------------------------------------|
| **Sort-then-Hash (`objecthash` / Merkle)** — sort child digests, then hash        | $O(k \log k)$  | **Configurable:** keep duplicates → Bag; deduplicate → Set | No (requires re-sorting)   | Cryptographically strongest and simplest; sorts fixed-width `bytes` digests (avoids `TypeError: '<'` on heterogeneous values). |
| **Additive Modular Multiset Hash (`MSet-Add-Hash`)** — $(\sum h(c_i)) \bmod 2^{256}$ | $O(k)$       | **Yes (Multiset/Bag)** — $h(x) + h(x) = 2h(x) \neq 0$     | **Yes** (`+` / `-`)        | Non-adversarial only: 256-bit modular sums are vulnerable to Wagner's $k$-sum attacks on chosen inputs ($O(2^{b/(1+\lg k)})$). |
| **Multiplicative Multiset Hash (`MuHash`)** — $(\prod h(c_i)) \bmod p$            | $O(k)$         | **Yes (Multiset/Bag)**                                    | **Yes** (`*` / inverse)    | Slower than additive; cryptographic strength requires a large prime (e.g., 3072-bit).          |
| **XOR combiner** — $\bigoplus h(c_i)$                                             | $O(k)$         | **Broken for multisets** ($x \oplus x = 0 \implies [1,1] \equiv []$) | Yes (mod 2 only)   | Trap: only safe when elements are deduplicated *first* and inputs are non-adversarial.         |

!!! note "Asymmetric entry hashing for mappings"
    For unordered mapping entries `(k, v)`, bind key and value asymmetrically:
    $h_{\text{entry}} = H(\text{'E'} \parallel h(k) \parallel h(v))$. A symmetric combination would cause
    `{"a": "b"}` to collide with `{"b": "a"}`.

#### Underlying Hash Primitives & Verified Collision Thresholds

`mappingtools` maintains a zero-runtime-dependency core (apart from `deprecated` on Python `< 3.13`). Below are the
birthday-paradox 50% collision thresholds ($\lfloor \sqrt{2 \cdot 2^b \ln 2} \rfloor$):

| Primitive                            | Dependency     | Digest Bits | 50% Collision Threshold   | Deterministic Across Runs? | Verdict                                                                     |
|:-------------------------------------|:---------------|:------------|:--------------------------|:---------------------------|:----------------------------------------------------------------------------|
| **`hashlib.blake2b`**                | stdlib (C)     | 64–512      | **128b:** $2.17 \times 10^{19}$<br>**256b:** $4.01 \times 10^{38}$ | Yes | **Best zero-dep default.** Fast on 64-bit CPUs; native `person=`/`salt=` domain separation. |
| **`hashlib.sha256`**                 | stdlib (C)     | 256         | $4.01 \times 10^{38}$     | Yes                        | Best for external interoperability and audit standards (JCS, ObjectHash).   |
| **`zlib.crc32` / `adler32`**         | stdlib (C)     | 32          | **77,162**                | Yes                        | **Reject for equality.** 50% collision at ~77k atoms is too fragile.        |
| **Builtin `hash()` (SipHash)**       | builtin (C)    | 64          | $5.06 \times 10^9$        | **No** (`PYTHONHASHSEED`)  | Transient in-memory canonical-tuple hashing only; never for persistence.    |
| **`xxhash` (`xxh3_128`) / `blake3`** | Optional extra | 128 / 256   | $2.17 \times 10^{19}$ / $4.01 \times 10^{38}$ | Yes | Clean **Escape Hatch** via pluggable hasher protocol if throughput demands it. |

#### Equivalence Control Knobs

A frozen, declarative equivalence specification (e.g., `Equivalence` / `AtomEquivalence`) composes orthogonal knobs:

| Dimension                         | Modes / Controls                                                                     | Edge Cases Handled                                              |
|:----------------------------------|:-------------------------------------------------------------------------------------|:----------------------------------------------------------------|
| **Sequence order & multiplicity** | `ORDERED` · `MULTISET` (`BAG`) · `SET`                                               | `[1, 1, 2]` vs. `[1, 2]` vs. `[2, 1, 1]`                        |
| **Mapping key order**             | `UNORDERED` (default) · `ORDERED`                                                    | JSON objects are unordered; Python dicts preserve order         |
| **String normalization**          | `case_sensitive` (use `.casefold()`, not `.lower()`) · whitespace strip/collapse · `unicode_norm` (`None` / `'NFC'` / `'NFKC'`) | `'ß'` vs. `'SS'`; `'é'` (U+00E9) vs. `'e\u0301'` |
| **Mapping filtering**             | `key_case_sensitive` · `ignore_keys` · `ignore_none_values`                          | Ephemeral metadata (`updated_at`, `etag`); `ignore_none_values` applies to mapping entries only (never lists); intra-mapping key collisions (`{'a': 1, 'A': 2}`) must raise `ValueError` or keep an entry bag rather than order-dependent overwrite |
| **Numeric & type strictness**     | `bool` always separate from `int` by default · `strict_numeric_types` (`1` vs. `1.0`) · `float_precision` (quantization) · `canonicalize_neg_zero` · `nan_equals_nan` | `True != 1`; unify finite integral floats via `int(v)` (avoids `2**53` precision loss and `10**400` `OverflowError`); run `canonicalize_neg_zero` **after** `float_precision` rounding (`-0.0001 -> -0.0 -> +0.0`); forbid `nan_equals_nan=False` in `fingerprint()` (non-reflexive Russell Paradox) and normalize all NaN bit patterns to one sentinel when `True` |
| **Container type strictness**     | `strict_container_types` (`tuple` vs. `list`, `OrderedDict` vs. `dict`)              | JSON-roundtripped `list` vs. in-memory `tuple`                  |
| **Custom projection & safety**    | Optional `normalizer: Callable[[Any], Any]` · ancestor-stack cycle guard             | Top-down `normalizer` with re-entry guard; ancestor-stack (not global `visited` set) so shared DAG subtrees `[x, x]` stay valid |

#### Critical Dissent ("Dennis Points")

!!! warning "1. Float-tolerance non-transitivity"
    `math.isclose(a, b, rel_tol=...)` is **not transitive**: $1.0 \sim 1.0005$ and $1.0005 \sim 1.001$, yet
    $1.0 \not\sim 1.001$. No hash function can satisfy $a \sim b \implies h(a) = h(b)$ for a non-transitive relation.
    Hashed float tolerance **must** use explicit quantization (e.g., rounding/bucketing), which is transitive, with
    documented boundary cliffs (e.g., `0.149999` vs. `0.150001`).

!!! tip "2. Exact canonical keys vs. cryptographic digests"
    Digest hashing (`blake2b`) earns its keep when composite atoms must be compact and hashable (`Resolver.UNION`,
    large-scale deduplication), when fixed-size $O(1)$ comparisons or persistent cross-run fingerprints are needed, or
    for Merkle subtree short-circuiting. For small in-memory atoms without persistence needs, canonicalizing to an
    immutable hashable structure — nested tagged tuples and `frozenset`s (e.g.,
    `('bag', frozenset(Counter(items).items()))` and `('dict', frozenset(entries))`; note `Counter` itself is a `dict`
    subclass and unhashable) — achieves **0% collision risk** over the exact same canonicalizer $\pi_{\text{spec}}$ and
    avoids requiring a total ordering (`<`) on heterogeneous Python values.

!!! note "3. Composition over kitchen-sink bloat"
    Do not bake equivalence or hashing flags (`case_sensitive=...`, `order_sensitive=...`, `hash_alg=...`) into
    `combine()`'s signature. Keep three orthogonal primitives instead:
    1. **Descent boundary** (`stop_when=...` on `combine()`): decides *what* is an atom.
    2. **Equivalence & fingerprinting** (standalone primitive): decides *when* two atoms are equivalent and computes a
       canonical key or digest.
    3. **Equivalence-aware resolvers & metrics** (factories such as `Resolver.strict(eq=...)`,
       `Resolver.union(eq=...)`, and `DecisionMetric.audit(eq=...)`): compose directly into `combine()`'s existing
       `op` and `decision_metrics` slots.

!!! tip "4. Short-circuiting `equal()` beats weight heuristics"
    For a single pairwise `eq.equal(a, b)`, hashing is never faster than direct structural comparison — and estimating
    subtree "weight" adds an extra pass while risking silent collision semantics past a threshold. Use direct
    short-circuiting structural comparison (failing fast on first mismatch with 0% collision risk), and drop to $O(k)$
    canonical keys/digests *only* inside unordered `SET`/`MULTISET` collections to avoid $O(k^2)$ pairwise matching.

---

## 3. Architectural Synthesis & Constraint Alignment

Evaluating the provisional direction against `PRINCIPLES.md` and repository invariants:

- **Symmetry (Noether):** Separating *topology* (descent boundary), *equivalence* (canonicalizer/digest), and *algebra*
  (conflict resolver) conserves complexity and avoids asymmetric parameter sprawl on `combine()`.
- **Falsifiability (Popper):** Every edge case discovered in `combine()` and hashing (`True == 1`, `NaN`, `-0.0`,
  `MISSING` dict/list asymmetry, XOR multiset cancellation, non-transitive float tolerance, container-conflict metric
  erasure) yields concrete adversarial test cases.
- **Efficiency (Shannon):** When `stop_when=None`, `combine()` retains its current fast path with zero context-object
  allocation. Hasher selection defaults to stdlib C `hashlib.blake2b` with optional escape hatches (`xxhash`/`blake3`).
  Pairwise `equal()` short-circuits without hashing or weight-probing passes.
- **Safety (The Golem):** Preserves zero runtime dependencies, immutability by default (frozen equivalence specs, no
  input mutation or wrapper pollution), and explicit injection with no hidden global state.
- **Clarity (Feynman):** Explicitly distinguishes exact canonicalization from lossy quantization and non-transitive
  `isclose` matching.
- **Consistency (Russell):** Enforces genuine equivalence relations (reflexive, symmetric, transitive) whenever hashing
  is used; rejects `isclose` hashing and XOR multiset hashing as mathematically unsound.
- **Functional Primitives & Reified Accessors:** Favors composable predicate/combinator callables over string-path DSLs
  or monolithic manager classes.

### Namespace Placement

Under `docs/design_decisions.md` (*Namespace as Intent*: `collectors`, `operators`, `optics`, `structures`,
`transformers`, plus `resolvers.py` and `traversal.py`):

- Equivalence-aware factories belong as `@classmethod`s on `Resolver` (`Resolver.strict(eq=...)`) and `DecisionMetric`
  (`DecisionMetric.audit(eq=...)`), directly following *Factory Method for Specialization* in `PRINCIPLES.md`.
- Concrete module placement for `Equivalence` (e.g., dedicated `equivalence.py` vs. `operators`/`transformers`) and
  `PathContext` / `StopPredicate` combinators (`traversal.py` vs. `operators.py`) will be finalized in the target EPs.

### Relationship to Existing Proposals

This exploration bridges three existing proposals without dragging in the experimental `visitors` module:

- **EP-002 (`TraversalModeRegistry`):** Subsumed as one input to Axis 1 (type-based atomicity).
- **EP-003 (`TraversalContext`):** Unary `parent`-bearing design cannot be reused verbatim for binary `combine()`;
  extract parentless `PathContext(lineage)` so unary, binary, and N-ary ops share one coordinate type.
- **EP-004 / EP-004-alt (`DecisionMetric`):** Reframing EP-004 from mirroring the *output data tree* to mirroring the
  *decision tree* (Path A) resolves atom-boundary and container-conflict metrics cleanly and supersedes `EP-004-alt`
  for Controlled Combine.

---

## 4. The Verdict / Actionable Design

### Settled Verdicts

1. **Controlled Descent (`stop_when`):** Add an optional `stop_when: StopPredicate | None = None` parameter to
   `combine()` with **negative polarity** (`True` = stop and invoke `op`). `StopPredicate` receives
   `(t1, t2, ctx: PathContext)` only on matching container pairs (`dict`/`dict`, `list`/`list`). `PathContext` is a
   frozen, parentless coordinate object (`lineage`, computed `depth` & `key`, lazy `.lens`). `Lens` stays pure;
   composable stop rules borrow `/` for vertical path composition and `&`/`|`/`~` for horizontal rule composition.
2. **Uniform First, Extensible Later (Option C $\rightarrow$ Option C+):** Start with `stop_when` (topology) and a
   single uniform `op` (algebra). Later heterogeneous per-field policies evolve cleanly into Option C+ via a
   `RouteResolver` in the `op` slot reusing the exact same `StopPredicate` rules.
3. **Dual-Mode Equivalence:** One shared normalization pass $\pi_{\text{spec}}$ backs:
   - `eq.canonicalize(x)` — exact immutable hashable key (tagged tuples / `frozenset`s, 0% collision risk).
   - `eq.fingerprint(x)` — deterministic `hashlib.blake2b` digest using Sort-then-Hash over fixed-width child `bytes`
     digests (with pluggable hasher escape hatch such as `xxhash`/`blake3`).
   - `eq.equal(a, b)` — direct short-circuiting structural comparison (no upfront weight heuristic), using $O(k)$
     canonical/digest matching only inside unordered `SET`/`MULTISET` collections.
4. **Decision-Tree Metrics (Path A, superseding `EP-004-alt`):** Reframe EP-004 so nested metric trees mirror the
   *decision tree* (emitting a single metric entry at atom boundaries and container-returning conflicts instead of
   re-entering winning containers), and let built-in metrics accept `Equivalence` just like `Resolver`. Accepted Path A
   trade-offs:
   - Three existing tests in `tests/operators/test_combine_with_metrics.py` (lines 109–160) intentionally change to
     reflect boundary decisions instead of mirroring winning container leaves.
   - `Resolver.VOID` deletions remain omitted from nested metric trees.
   - Unilateral `MISSING` metric behavior over unary atom rules (Axes 1–3) must be decided explicitly in
     [EP-0005](../../proposals/EP-0005-controlled-descent-combine.md).
5. **Phased Rollout:**
   - **Phase 0 — Prerequisite `fix:` PR (Bucket 1, decoupled from EP design):** Preserve dict key insertion order
     (`dict.fromkeys(chain(t1, t2))`), accept non-`list` `Iterable`s for `decision_metrics` (and raise `TypeError` on
     invalid types), guard both-sides-`MISSING`, check container identity (`is`) before deep `==`, and enforce exact
     type matching (`type(a) is type(b)`) in `Resolver.STRICT` and built-in metrics.
   - **Phase 1 — [EP-0005](../../proposals/EP-0005-controlled-descent-combine.md) (Controlled Descent for `combine()`):**
     `PathContext`, `stop_when`, rule combinators, Path A boundary metrics, and `Resolver.MARK` nullification fix.
   - **Phase 2 — [EP-0006](../../proposals/EP-0006-structural-equivalence-and-fingerprinting.md) (Structural Equivalence
     & Fingerprinting):** `Equivalence`, `canonicalize()` / `fingerprint()` / `equal()`, equivalence-aware `Resolver` &
     `DecisionMetric` factories, `NaN` policy, and unilateral cloning decisions.

### EP-Level Details Remaining

1. Final module/namespace placement for `Equivalence`, `PathContext`, and `StopPredicate` combinators.
2. Return type, representative-selection rule, and `reduce()` closure contract for `Resolver.union(eq=...)`.
3. Unilateral `MISSING` metric descent behavior when unary `stop_when` rules (Axes 1–3) match a single-sided subtree.

---

## 5. Related Enhancement Proposals & Artifacts

### Codebase References

- `src/mappingtools/operators.py` (`_combine`, `combine`)
- `src/mappingtools/resolvers.py` (`Resolver`, `LogicalResolver`, `NumericResolver`, `DecisionMetric`)
- `src/mappingtools/traversal.py` (`TraversalMode`, `TraversalModeRegistry`)
- `tests/operators/test_combine.py`
- `tests/operators/test_combine_with_metrics.py`

### Related Proposals (in `docs/proposals/`)

- `docs/proposals/EP-0005-controlled-descent-combine.md` — Draft EP for `PathContext`, `stop_when`, composable rules, and
  decision-tree boundary metrics
- `docs/proposals/EP-0006-structural-equivalence-and-fingerprinting.md` — Draft EP for `Equivalence`,
  `canonicalize()` / `fingerprint()` / `equal()`, and equivalence-aware resolver/metric factories
- `docs/proposals/EP-002_transformer_traversal_modes.md` — Type-based traversal mode overrides
- `docs/proposals/EP-003_context_aware_traversal.md` — `TraversalContext` (`key`, `parent`, `lineage`, `depth`)
- `docs/proposals/EP-004_decision_metrics.md` — Implemented nested decision metrics for `combine()`
- `docs/proposals/EP-004-alt_decision_metrics_redesign.md` — Local untracked reference draft (superseded for Controlled
  Combine by Path A decision-tree metrics)
- `docs/proposals/reviews/EP-004_noether_review.md` — Local untracked symmetry review documenting container-conflict
  shape divergence
