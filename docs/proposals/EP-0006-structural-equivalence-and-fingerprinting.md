---
title: "EP-0006: Structural Equivalence, Canonicalization & Fingerprinting"
description: "Introduce a lean, declarative Equivalence primitive providing short-circuiting equality, exact canonical keys, versioned streaming TLV fingerprints, and equivalence-aware Resolver and DecisionMetric integrations."
icon: lucide/fingerprint
status: implemented
---

# EP-0006: Structural Equivalence, Canonicalization & Fingerprinting

| Field | Value |
| :--- | :--- |
| **EP** | 0006 |
| **Title** | Structural Equivalence, Canonicalization & Fingerprinting |
| **Author** | Eran Rivlis & Antigravity |
| **Sponsor** | Eran Rivlis |
| **Delegate** | The MappingTools Council |
| **Status** | Implemented |
| **Type** | Standards Track |
| **Created** | 2026-12-23 |
| **Updated** | 2026-12-25 |

## Abstract

This proposal introduces a lean, zero-dependency `Equivalence` specification in a new `mappingtools.equivalence` module,
implementing the second architectural phase concluded in [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md),
complementing [EP-0005](EP-0005-controlled-descent-combine.md), and incorporating the 8-member MappingTools Council
review. A single shared normalization pipeline backs **four symmetric operations**: `equal()` (short-circuiting,
0%-collision comparison), `canonicalize()` (exact immutable `tuple` keys), `fingerprint()` (versioned streaming TLV
`hashlib.blake2b` Merkle digests with a 0-arg `HasherFactory` escape hatch), and `fingerprint_hex()` (convenience hex
string). Equivalence composes cleanly into `combine()` via `Resolver.strict(eq, *, keep='first')`,
`Resolver.union(eq, *, keep='first')` (returning a standalone frozen, slotted `AtomUnion` collection), and
`DecisionMetric.<MEMBER>.with_equivalence(eq, *, name=None)` (returning a frozen `BoundDecisionMetric` callable that
preserves uppercase metric keys and `.of()` parity).

## Motivation

Once [EP-0005](EP-0005-controlled-descent-combine.md) allows composite `dict` and `list` nodes to arrive at conflict
resolution as singular atoms, built-in equality and hashing primitives fail:

- **`Resolver.UNION` crashes:** `frozenset([first])` raises `TypeError: unhashable type: 'dict'` / `'list'` on
  composite atoms.
- **Rigid Python `==`:** `Resolver.STRICT` and all built-in `DecisionMetric` evaluators cannot express domain
  equivalence rules — for example, treating tag lists `['admin', 'ops']` and `['OPS', 'admin']` as equivalent sets,
  ignoring ephemeral fields like `updated_at`, or unifying `1` and `1.0` while keeping `True` distinct from `1`.
- **Metric / resolver mismatch:** If `Resolver.strict(eq)` treats two atoms as identical under an equivalence relation,
  `DecisionMetric.AUDIT` and `CONFLICT_COUNT` must evaluate conflicts under that *same* equivalence relation or they
  report false conflicts.
- **Cross-run determinism:** Python's built-in `hash()` is randomized per process via `PYTHONHASHSEED`, making it unsafe
  for persistent checksums, caching, or audit logs.

## Rationale

The design factors atom comparison and hashing into two orthogonal stages:

$$\text{Atom } A \xrightarrow{\ \pi_{\text{spec}}\ \text{(Normalization / Quotient Map)}\ } \text{Canonical Form} \xrightarrow{\ H_{\text{alg}}\ \text{(Versioned Streaming TLV Digest)}\ } \text{Fingerprint}$$

This revision synthesizes [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md) and the full 8-member
MappingTools Council review (Noether, Popper, Shannon, The Golem, Feynman, Russell, The Steward, and The Explorer):

- **Symmetry (Noether):**
  - Rather than adding equivalence or hashing flags onto `combine()`, equivalence is encapsulated as a standalone value
    object composed into `op` and `decision_metrics`.
  - Four symmetric verbs anchor `Equivalence`: `equal()`, `canonicalize()`, `fingerprint()`, and `fingerprint_hex()`.
    (`fingerprint` expresses equivalence-class identity better than low-level `digest`, while `fingerprint_hex` avoids
    mixing two metaphors like `fingerprint`/`hexdigest`.)
  - On `Resolver`, only 2 of 14 members depend on value equality (`STRICT`, `UNION`), justifying `@classmethod`
    factories `Resolver.strict(eq, *, keep='first')` and `Resolver.union(eq, *, keep='first')` with symmetric `keep=`.
    On `DecisionMetric`, **all 5 of 5 members** share the exact same `(eq, *, name=None)` parameterization, justifying a
    single instance method `DecisionMetric.<MEMBER>.with_equivalence(eq, *, name=None)`.
- **Consistency (Russell) — Always a Valid Equivalence Relation:**
  - Hardwiring `bool` distinct from `int`/`float`, `-0.0 -> +0.0`, `NaN == NaN`, and `RAISE` on normalized key
    collisions guarantees every `Equivalence` instance is reflexive, symmetric, and transitive — eliminating the `-0.0`,
    `SET`+`NaN`, and `ORDERED`+`BAG` paradoxes by construction.
  - Across the entire valid v1 input domain, all three core checks obey the **universal Oracle Invariant**:
    $$\text{eq.equal}(a, b) \iff \text{eq.canonicalize}(a) == \text{eq.canonicalize}(b) \iff \text{eq.fingerprint}(a) == \text{eq.fingerprint}(b)$$
    (with cryptographic collision resistance on `fingerprint()`).
  - Splitting `strict_numeric_types` from hardwired `bool` separation lets callers accept JSON `1 == 1.0` without
    accepting `True == 1`.
  - `math.isclose` is excluded because it is non-transitive ($1.0 \sim 1.0005 \sim 1.001$ yet $1.0 \not\sim 1.001$).
- **Efficiency (Shannon):**
  - **Direct short-circuiting `equal()`** beats upfront weight heuristics: fails fast on the first differing key/child
    with 0% collision risk and zero digest allocation, using direct `set`/`Counter` checks inside unordered collections
    and direct `dict.get()` lookup on unfiltered `str`-keyed mappings.
  - **Per-container Merkle digests + inline scalar/entry streaming:** Scalars and mapping entry framing stream directly
    into the enclosing container's `Hasher` (eliminating per-scalar and per-entry `blake2b` allocations — ~22× fewer
    hashers than naive per-node hashing on typical JSON trees), while caching fixed-width container digests keeps
    shared diamond DAGs strictly $O(N)$ in both time and memory and bit-for-bit identical to unrolled trees.
  - **Zero $O(M^2)$ cliff in `Resolver.union(eq)`:** A dedicated slotted `AtomUnion` caches `(_entries, _eq)`, turning
    `functools.reduce()` over $M$ atoms from $O(M^2)$ canonicalizations (~6.63 s at $M=1{,}000$) into $O(M)$ (~41 ms).
  - **Precomputed `__post_init__` state:** Normalizing `ignore_keys` once at construction eliminates per-lookup
    normalization overhead (~6× faster) and prevents Python's `True in {1}` / `1.0 in {1}` bugs.
  - **Zero-dep stdlib C default with Escape Hatch:** `hashlib.blake2b` ships in stdlib, runs identically fast at 32 B
    vs. 16 B (same 512-bit internal compression), and matches `sha256`/`blake3` strength. A 0-arg `HasherFactory`
    lets callers pass `hashlib.sha256`, `xxhash.xxh3_128`, or `blake3.blake3` directly with zero lambda shims.
- **Safety (The Golem):**
  - `Equivalence` is `@dataclass(frozen=True, slots=True, kw_only=True)` with eager `__post_init__` validation
    (rejecting bare `str`/`bytes` for `ignore_keys`, `bool`/negative `float_precision`, invalid enums, non-callables).
  - Container-only active `ancestors` stack catches genuine cycles while call-scoped DAG memoization prevents $2^d$
    diamond-DAG DoS.
  - Single-shot top-down `normalizer` invocation per node eliminates both infinite recursion on fresh `dict(x)` copies
    and GC `id()`-reuse false cycles.
  - Fixed short `blake2b(person=b'mt.eq.v1')` eliminates the 16-byte `PERSON_SIZE` crash and zero-pad collisions.
  - `reprlib`-bounded formatting in `Resolver.strict(eq)` and `AUDIT` prevents OOM/DAG hangs and truncates large atoms.
  - Fail-closed `TypeError` on unsupported types prevents non-deterministic address-based `repr()`/`id()` hashing.
- **Harmony (The Steward):**
  - Lean v1 (10 fields, 1 enum `SequenceMode`, focused JSON + core Python containers) mirrors EP-0005's scope
    discipline. Narrower toggles (`whitespace`, `unicode_norm`, `key_collision_policy='bag'`, extended stdlib scalars)
    defer cleanly to v1.1+ via the `normalizer=` escape hatch.
  - Top-level `mappingtools.equivalence` matches `aggregations`, `resolvers`, `traversal`, and `typing`.

## Specification

### 1. Prerequisites, Module Placement & Public Exports

**Prerequisites:**

1. Phase 0 `fix/combine-baseline-bugs` (non-`list` `Iterable` `decision_metrics`, container identity ordering, exact
   `bool`/`int` checks in baseline `resolvers.py`).
2. [EP-0005](EP-0005-controlled-descent-combine.md) Path A decision-tree boundary metrics (so `combine()` invokes
   equivalence-aware `DecisionMetric`s directly at stopped composite boundaries instead of descending into winning
   containers).

| Symbol | Module | Purpose |
| :--- | :--- | :--- |
| `FORMAT_VERSION` | `mappingtools.equivalence` | `Final[int] = 1` wire-format version constant |
| `SequenceMode` | `mappingtools.equivalence` | `Enum`: `ORDERED`, `MULTISET`, `SET` |
| `Hasher` | `mappingtools.equivalence` | `Protocol`: `update(data: bytes, /) -> None`, `digest() -> bytes` |
| `HasherFactory` | `mappingtools.equivalence` | `TypeAlias = Callable[[], Hasher]` (0-arg factory) |
| `Equivalence` | `mappingtools.equivalence` | Frozen, slotted, `kw_only=True` declarative spec + `STRICT`/`JSON` presets |
| `AtomUnion` | `mappingtools.resolvers` | Dedicated frozen, slotted `Collection[Any]` (NOT a `tuple` subclass) |
| `BoundDecisionMetric` | `mappingtools.resolvers` | Frozen, slotted callable exposing `.name`, `.__name__`, `__call__`, and `.of()` |
| `Resolver.strict(eq, *, keep='first')` | `mappingtools.resolvers` | `@classmethod` returning `Combine[Any]` |
| `Resolver.union(eq, *, keep='first')` | `mappingtools.resolvers` | `@classmethod` returning `Callable[[Any, Any], AtomUnion]` |
| `DecisionMetric.with_equivalence(eq, *, name=None)` | `mappingtools.resolvers` | Instance method returning `BoundDecisionMetric` |

Zero runtime dependencies are added. `mappingtools.equivalence` uses Python `>=3.11` stdlib only.

```python
FORMAT_VERSION: Final[int] = 1

class SequenceMode(Enum):
    """Defines sequence order and multiplicity semantics."""
    ORDERED = 'ordered'
    MULTISET = 'multiset'
    SET = 'set'

class Hasher(Protocol):
    def update(self, data: bytes, /) -> None: ...
    def digest(self) -> bytes: ...

HasherFactory: TypeAlias = Callable[[], Hasher]
```

### 2. The `Equivalence` Specification (10 Fields, `kw_only=True`)

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class Equivalence:
    """Declarative, immutable specification defining structural atom equivalence."""

    sequence_mode: SequenceMode = SequenceMode.ORDERED
    ordered_mappings: bool = False

    # String & key matching
    case_sensitive: bool = True              # Applies to values (str.casefold() when False)
    key_case_sensitive: bool | None = None   # None inherits case_sensitive

    # Mapping filtering
    ignore_keys: frozenset[Any] = frozenset()  # Accepts non-str/bytes Iterable; coerced to frozenset
    ignore_none_values: bool = False           # Mappings only (never drops None from lists)

    # Numeric & container strictness
    strict_numeric_types: bool = True        # False unifies 1 and 1.0 via int(v) when finite & integral
    strict_container_types: bool = True      # False treats list/tuple or dict/OrderedDict as same kind
    float_precision: int | None = None       # Non-negative int decimal places (banker's rounding)

    # Custom domain projection (single-shot top-down per visited node)
    normalizer: Callable[[Any], Any] | None = None

    # Precomputed private slots (init=False, repr=False, compare=False)
    _effective_key_case_sensitive: bool = field(init=False, repr=False, compare=False)
    _canonical_ignore_keys: frozenset[Any] = field(init=False, repr=False, compare=False)
    _has_mapping_filter: bool = field(init=False, repr=False, compare=False)
    _has_key_norm: bool = field(init=False, repr=False, compare=False)

    STRICT: ClassVar['Equivalence']
    JSON: ClassVar['Equivalence']
```

**Hardwired invariants (not user-configurable in v1):**

- **`bool` is always distinct from `int` and `float`** (`True != 1`, `False != 0`, `True != 1.0`).
- **`-0.0` always canonicalizes to `+0.0`** (after `float_precision` rounding, matching Python `==` and RFC 8785 JCS).
- **`NaN` always matches `NaN`** (all NaN bit patterns collapse to one sentinel, preserving reflexivity).
- **Normalized key collisions always raise `ValueError`** (e.g., `{'a': 1, 'A': 2}` with `key_case_sensitive=False`).

**Eager `__post_init__` validation:**

- `sequence_mode`: must satisfy `isinstance(sequence_mode, SequenceMode)` (`TypeError`).
- Boolean fields (`ordered_mappings`, `case_sensitive`, `ignore_none_values`, `strict_numeric_types`,
  `strict_container_types`): must be `bool` (`TypeError`); `key_case_sensitive` must be `None` or `bool` (`TypeError`).
- `float_precision`: `None`, or `int` (not `bool`, else `TypeError`) with `>= 0` (else `ValueError`).
- `normalizer`: `None` or `callable(normalizer)` (`TypeError`).
- `ignore_keys`: reject `str`, `bytes`, `bytearray` (`TypeError`, preventing `'id'` from splitting into `{'i', 'd'}`);
  coerce any other `Iterable` into `frozenset` (keeping `Equivalence` immutable and hashable); pre-canonicalize every
  entry using the key-context canonicalizer into `_canonical_ignore_keys` (fixing both `key_case_sensitive=False` case
  mismatch and Python's `True in {1}` / `1.0 in {1}` drops).

**Built-in presets & derivation helper:**

- `Equivalence.STRICT = Equivalence()` — strict numeric and container types (`list != tuple`, `dict != OrderedDict`),
  unordered mappings, ordered sequences, case-sensitive.
  *Note vs. `Resolver.STRICT`:* `Equivalence.STRICT` treats `NaN == NaN` and `-0.0 == +0.0`, whereas baseline
  `Resolver.STRICT` uses Python `==` (where `NaN != NaN` and `type(a) is type(b)` applies).
- `Equivalence.JSON = Equivalence(strict_numeric_types=False, strict_container_types=False)` — models JSON *value
  equivalence* (`1 == 1.0`, `list == tuple`, `dict == OrderedDict`, unordered mappings, ordered sequences). It does
  **not** reject `NaN`, `±Infinity`, or non-JSON Python types like `bytes`/`tuple`/`set`.
- `eq.replace(**changes: Any) -> Equivalence` — wraps `dataclasses.replace(self, **changes)` for ergonomic derivation
  from `STRICT` / `JSON`.
- **Hashability:** `Equivalence` is hashable whenever `normalizer` is hashable (`None`, functions, frozen callables).

### 3. Supported Type Universe & Normalization Pipeline ($\pi_{\text{spec}}$)

#### Built-in v1 Type Domain (Fail-Closed)

Unsupported types raise `TypeError` consistently across `equal()`, `canonicalize()`, `fingerprint()`, and
`fingerprint_hex()` (directing callers to project custom types via `normalizer=`). No address-based `repr()`/`id()`
fallback is ever used.

| Category | Accepted Types | Notes |
| :--- | :--- | :--- |
| **Scalars (exact type)** | `None`, `bool`, `int`, `float`, `str`, `bytes`, `bytearray`, `MISSING` | Exact `type(v) is ...` checks prevent `IntEnum`/`StrEnum` from silently locking into raw `int`/`str` wire tags before v1.1 `Enum` support. `bytes`/`bytearray` share a binary tag, stay untouched by `case_sensitive`, and are never treated as sequences. `MISSING` (`mappingtools.typing`) uses a deterministic sentinel tag (no memory address). |
| **Mappings** | Any `collections.abc.Mapping` | Read-only access via `.items()` / `.get()` (never mutates `defaultdict`). |
| **Sequences** | `list`, plain `tuple` | Controlled by `sequence_mode` and `strict_container_types`. |
| **NamedTuple** | `tuple` subclass with `isinstance(getattr(type(v), '_fields', None), tuple)` | Always preserves field order and `(cls.__module__, cls.__qualname__)` tag so `Point(1, 2)` never collides with `[1, 2]` or `(1, 2)` even under `strict_container_types=False` or `SequenceMode.SET`. |
| **Native Sets** | `set`, `frozenset` | Recursively normalized; always order-independent deduplicated; distinct tag from `list`/`tuple` even under `SequenceMode.SET`. |
| **AtomUnion** | `mappingtools.resolvers.AtomUnion` | Recursively normalized; dedicated `'atom_union'` unordered set tag (never aliases `tuple`/`list`). |

#### Pipeline Rules (Exact Order)

1. **Container-only cycle guard & call-scoped DAG memoization:**
   - Track `id(node)` in `ancestors: set[int]` **only for containers** (never scalars). If `id(node)` is already active,
     raise `ValueError('Circular reference detected during equivalence evaluation')`; discard in `finally`.
   - Maintain call-scoped `memo` keyed by `(id(raw_node), active_cs)` (safe because the input root keeps all raw
     containers strongly referenced for the entire call; requires a pure, deterministic `normalizer`). Shared diamond DAGs
     (`[x, x]` nested 50 levels deep) run in $O(N)$ time and $O(N)$ memory.
   - Deep non-cyclic trees beyond Python's recursion limit raise `RecursionError` (finite-acyclic containment assumption,
     matching EP-0005).
2. **Single-shot top-down `normalizer`:**
   - If `self.normalizer is not None`, invoke `node = self.normalizer(raw_node)` **at most once per visited node on
     entry**, before type dispatch (never re-feeding its return value back into `normalizer`, so immutable normalizers
     like `lambda x: dict(x)` never infinite-loop).
   - Add `id(raw_node)` — and `id(node)` when `node is not raw_node` and `node` is a container — to `ancestors` while
     retaining live references on the call frame.
   - `normalizer` must be **pure, deterministic, and non-mutating**. Exceptions propagate **fail-fast**.
   - Mapping keys pass through the exact same recursive pipeline (including `normalizer`) with
     `active_cs = _effective_key_case_sensitive`.
3. **Strings (`type(v) is str`):** Apply `v.casefold()` when `active_cs` is `False`.
4. **Numbers & booleans:**
   - `bool`: always tagged `'bool'`.
   - `int`: arbitrary precision preserved (`'int'`).
   - `float`:
     - `math.isnan(v)` $\to$ single `'nan'` sentinel.
     - `math.isinf(v)` $\to$ `('float', v)` (`+inf` and `-inf` stay distinct; skipped by `round()` and `int()`).
     - Finite: if `float_precision is not None`, `v = round(v, float_precision)` (IEEE-754 banker's rounding; note
       quantization boundary cliffs in "How to Teach This").
     - Normalize signed zero: `if v == 0.0: v = 0.0` **after** rounding (so `-0.0001 -> -0.0 -> +0.0`).
     - If `not strict_numeric_types` and `v.is_integer()`, coerce to `int(v)` (`('int', int(v))`), preserving `2**53 + 1`
       and `10**5000` with zero precision loss or `OverflowError`.
5. **Mappings (`isinstance(v, Mapping)`):** Strict per-entry order:
   1. Normalize key using key-context pipeline (`active_cs = _effective_key_case_sensitive`).
   2. Skip entry if canonical key is in `_canonical_ignore_keys`.
   3. Normalize value (running `normalizer` once on value); if `ignore_none_values` and normalized value is `None`, skip
      entry (mappings **only** — never lists).
   4. Check duplicate normalized keys in this mapping; raise `ValueError('Duplicate normalized key ...')` if colliding.
   5. Apply `ordered_mappings` (`False` = unordered, `True` = insertion order) and `strict_container_types`.
6. **Sequences (`list`, plain `tuple`):** Apply `strict_container_types` and `sequence_mode` (`ORDERED`, `MULTISET`,
   `SET`).
7. **Native `set`/`frozenset` & `AtomUnion`:** Recursively normalize elements; deduplicate without order.

### 4. The Four Core Methods & Streaming TLV Wire Format

#### Which Method Should I Call?

| Method | Return | Best For | Collision Risk |
| :--- | :--- | :--- | :--- |
| `eq.equal(a, b)` | `bool` | Pairwise comparison (short-circuits, zero digest allocation) | 0% |
| `eq.canonicalize(x)` | `tuple[Any, ...]` | Exact in-memory `dict`/`set` keys, `CategoryCollector`, test oracle | 0% |
| `eq.fingerprint(x, *, digest_size=None, hasher=None)` | `bytes` | Compact fixed-width binary digests, content-addressed caches | $\le 2^{-128}$ (32 B default) |
| `eq.fingerprint_hex(x, *, digest_size=None, hasher=None)` | `str` | Hex strings for JSON/logs/Redis/SQL keys, `map(eq.fingerprint_hex, ...)` | $\le 2^{-128}$ (32 B default) |

#### 4.1 `eq.canonicalize(value: Any) -> tuple[Any, ...]`

Always returns an immutable, hashable `tuple` (0% collision risk, no total ordering `<` required on heterogeneous
elements):

- Scalars: `('none',)`, `('bool', True)`, `('bool', False)`, `('int', v)`, `('float', v)`, `('nan',)`, `('str', s)`,
  `('bytes', b)`, `('missing',)`.
- Ordered sequence: `('seq', tuple(items))`.
- Multiset: `('multiset', frozenset(Counter(items).items()))` (raw `Counter` is unhashable).
- Sequence set: `('set', frozenset(items))`.
- Native `set`/`frozenset`: `('py_set', frozenset(items))`.
- `AtomUnion`: `('atom_union', frozenset(items))`.
- `NamedTuple`: `('namedtuple', (cls.__module__, cls.__qualname__), tuple(items))`.
- Ordered mapping: `('odict', tuple((k, v) for k, v in entries))`.
- Unordered mapping: `('dict', frozenset(entries))`.
- When `strict_container_types=True`, every `list`, plain `tuple`, `set`, `frozenset`, and `Mapping` tuple above is
  wrapped uniformly as `('typed', (cls.__module__, cls.__qualname__), inner)` (avoiding cross-module bare `__name__`
  collisions).

#### 4.2 `eq.fingerprint(...) -> bytes` & `eq.fingerprint_hex(...) -> str`

```python
def fingerprint(
    self,
    value: Any,
    *,
    digest_size: int | None = None,
    hasher: HasherFactory | None = None,
) -> bytes: ...

def fingerprint_hex(
    self,
    value: Any,
    *,
    digest_size: int | None = None,
    hasher: HasherFactory | None = None,
) -> str:
    return self.fingerprint(value, digest_size=digest_size, hasher=hasher).hex()
```

- **Parameter validation:**
  - If `hasher is not None and digest_size is not None`: raise `ValueError` (custom 0-arg factories control their own
    digest size; never silently ignore `digest_size`).
  - If `hasher is None`: `size = 32 if digest_size is None else digest_size`. Reject `bool` or non-`int` (`TypeError`)
    and `not (1 <= size <= 64)` (`ValueError`). Default factory is
    `lambda: hashlib.blake2b(digest_size=size, person=b'mt.eq.v1')` (8 bytes — well within BLAKE2b's 16-byte
    `PERSON_SIZE` limit).
  - Custom `HasherFactory` plugs in directly with zero lambdas: `hashlib.sha256`, `xxhash.xxh3_128`, `blake3.blake3`,
    or `functools.partial(hashlib.blake2b, digest_size=16)`.

**Complete v1 Streaming TLV Wire Format (`FORMAT_VERSION = 1`):**

| Tag Byte | Meaning | Payload Framing |
| :--- | :--- | :--- |
| `0x00` | `None` | none |
| `0x01` / `0x02` | `False` / `True` | none |
| `0x03` | `int` | `>Q byte_len` + minimal signed big-endian two's complement `n.to_bytes(((n + (n < 0)).bit_length() + 8) // 8, 'big', signed=True)` (avoids Python 3.11+ 4,300-digit `str()` `ValueError`) |
| `0x04` | `float` (finite / `±inf`) | `struct.Struct('>d').pack(v)` (8-byte IEEE-754 big-endian) |
| `0x05` | `NaN` | none |
| `0x06` | `str` | `>Q byte_len` + UTF-8 bytes |
| `0x07` | `bytes` / `bytearray` | `>Q byte_len` + raw bytes |
| `0x08` | `MISSING` | none |
| `0x10` | `SEQ` (ordered) | `>Q count` + streamed element frames |
| `0x11` | `MULTISET` | `>Q count` + sorted element child digests (duplicates kept) |
| `0x12` | `SET` | `>Q unique_count` + sorted unique element child digests |
| `0x13` | `PY_SET` (`set`/`frozenset`) | `>Q unique_count` + sorted unique element child digests |
| `0x14` | `ATOM_UNION` | `>Q unique_count` + sorted unique element child digests |
| `0x15` | `NAMED_TUPLE` | `str_tlv(module)` + `str_tlv(qualname)` + `>Q count` + streamed field frames |
| `0x20` | `DICT` (unordered) | `>Q count` + entries sorted by `key_bytes`, each framed as `0x22 + key_bytes + val_frame` |
| `0x21` | `ODICT` (ordered) | `>Q count` + entries in order, each framed as `0x22 + key_frame + val_frame` |
| `0x22` | `ENTRY` | mapping key-value separator (asymmetric binding: `{'a': 'b'} != {'b': 'a'}`) |
| `0x29` | `CONTAINER_DIGEST` | fixed-width memoized container child digest bytes emitted into parent stream |
| `0x30` | `TYPED_CONTAINER` | `str_tlv(module)` + `str_tlv(qualname)` prefix inside container hash when `strict_container_types=True` |

- **Per-container Merkle digest + inline streaming:** Scalars and mapping entry framing stream directly into the
  enclosing container's `Hasher` (zero per-scalar and zero per-entry `blake2b` objects). Each container hashes once into
  a fixed-width digest cached in `memo[(id(raw_node), active_cs)]` and emits `0x29 + digest` into its parent —
  guaranteeing bit-for-bit parity between shared diamond DAGs and unrolled trees in $O(N)$ time and $O(N)$ memory.
- **Exact duplicate-key check for unordered mappings:** Track `seen_key_bytes` for keys containing no child-hashed
  unordered elements (0% false collision); if a key contains an unordered child digest, verify duplicates against
  canonical key equality so even `digest_size=1` never triggers a false duplicate-key `ValueError`.
- **Stability & scope disclaimer:** Digests are `mappingtools`'s versioned canonical TLV format (`FORMAT_VERSION = 1`),
  **not** RFC 8785 JCS. Digests are content-canonical (not bound to the `Equivalence` config itself, because arbitrary
  `normalizer` callables are not cross-run serializable); callers storing digests from multiple `Equivalence` configs in
  one keyspace should namespace keys explicitly.

#### 4.3 `eq.equal(left: Any, right: Any) -> bool`

Direct short-circuiting recursive comparison obeying the exact same $\pi_{\text{spec}}$ rules and 0% collision risk
(**no** `fingerprint()` fallback):

- **No blind `left is right` bypass** (would skip cycle detection and duplicate-key validation). Memoize completed
  `(id(raw_left), id(raw_right), active_cs)` pairs for DAG containment.
- **No pre-filter `len()` short-circuit** when `ignore_keys`, `ignore_none_values`, `normalizer`, or `SET`
  deduplication is active.
- **Fast path for unfiltered mappings:** When `not self._has_mapping_filter and not self._has_key_norm` and all keys
  are exact `str`, check `len(left) != len(right)` in $O(1)$ and probe `right.get(k, _MISSING)` directly (zero
  intermediate dict allocation, never mutating `defaultdict`).
- **Ordered/multiset `len()` short-circuit:** Valid when lengths match before element normalization (`ORDERED`,
  `MULTISET`).
- **Direct `set`/`Counter` matching:** Inside `SET`, `PY_SET`, `ATOM_UNION`, and `MULTISET`, compare `set == set` or
  `Counter == Counter` of element canonical keys directly (no extra `frozenset` copy).
- **Mapping validation before value comparison:** Normalize and check duplicate keys before comparing values so
  `ValueError` on colliding keys never depends on dict insertion order.

### 5. `AtomUnion`, `Resolver` & `DecisionMetric` Integration (`mappingtools.resolvers`)

1. **`AtomUnion(Collection[Any])`:**
   - Dedicated frozen, slotted class (`__slots__ = ('_entries', '_eq')`, NOT inheriting from `tuple`, `list`, or `dict`).
   - Stores insertion-ordered `_entries: dict[Hashable, Any]` keyed by `_eq.canonicalize(item)`.
   - Implements:
     - `__iter__`: yields representative atoms in insertion order.
     - `__len__`: number of distinct equivalence classes.
     - `__contains__`: $O(1)$ equivalence-aware lookup (`self._eq.canonicalize(item) in self._entries`).
     - `__eq__`: strictly `AtomUnion`-only (`type(other) is not AtomUnion -> NotImplemented`), order-insensitive
       structural multiset equality via `Counter(Equivalence.STRICT.canonicalize(v) for v in ...)` — restoring
       commutativity for all distinct atoms $a \not\sim b$ and preventing `AtomUnion((1, 2)) == (1, 2)` or `[1, 2]`.
     - `__repr__`: `reprlib`-bounded `AtomUnion(...)`.
     - `__hash__ = None` (unhashable; consistent with holding unhashable `dict`/`list` atoms).
   - Stays atomic in `combine()`, is never unpacked by `Resolver.ALL`, and fails closed in `json.dumps()` (serialize via
     `list(u)` or `mappingtools.transformers.simplify(u)`).
   - **Shallow immutability / aliasing disclosure:** `AtomUnion` stores live references to input atoms; mutating an input
     `dict`/`list` inside `AtomUnion` mutates it and retroactively breaks its uniqueness invariant.

2. **`Resolver.strict(eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Combine[Any]`:**
   - Validates `isinstance(eq, Equivalence)` and `keep in ('first', 'last')` eagerly.
   - Returns `first` (`keep == 'first'`) or `last` (`keep == 'last'`) when `eq.equal(first, last)`, else raises
     `ValueError` with `reprlib`-bounded atom formatting.

3. **`Resolver.union(eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Callable[[Any, Any], AtomUnion]`:**
   - Validates `isinstance(eq, Equivalence)` and `keep in ('first', 'last')` eagerly.
   - Note return annotation `Callable[[Any, Any], AtomUnion]` (NOT invariant `Combine[AtomUnion]`, which forbids passing
     arbitrary `dict`/`list` inputs).
   - Reuses `_entries` directly when an operand is an `AtomUnion` with `operand._eq == eq` ($O(M)$ canonicalizations across
     `reduce()`), re-canonicalizing only raw atoms or `AtomUnion`s built under a different `Equivalence`.
   - **Algebraic laws:** Strictly **associative** for both `keep='first'` and `keep='last'`, idempotent on `AtomUnion`
     (not on raw scalars, mirroring `Resolver.UNION`), commutative on distinct atoms $a \not\sim b$ (via order-insensitive
     `AtomUnion.__eq__`), and representative-order dependent when $a \sim b$ with $a \neq b$ (with `keep='last'`
     replacing the representative in place at the first-seen slot).

4. **`BoundDecisionMetric` & `DecisionMetric.with_equivalence(self, eq: Equivalence, *, name: str | None = None) -> BoundDecisionMetric`:**
   - Validates `isinstance(eq, Equivalence)` and non-empty `str` `name` eagerly.
   - Returns a frozen, slotted `BoundDecisionMetric(name, operator)` exposing:
     - `.name` and `.__name__` defaulting to `self.name` (`'AUDIT'`, `'CHANGELOG'`, `'CHANGE_COUNT'`, `'CONFLICT_COUNT'`,
       `'PROVENANCE'`), preventing the silent `'metric'` overwrite bug in `operators.py:153-155`. Optional `name=` lets
       callers run two different `Equivalence` specs side by side in one `combine()`.
     - `__call__(t1, t2, resolved)` and `.of(combined_tree, side)` (full parity with `DecisionMetric` enum members).
   - Exact semantics for all 5 metrics:
     - **`AUDIT`:** `'clean'` if unilateral or `eq.equal(t1, t2)`, else `reprlib`-bounded
       `f"conflict: `{_fmt(t1)}` vs `{_fmt(t2)}` -> `{_fmt(resolved)}`"`.
     - **`CHANGELOG`:** `'added'` if `t1 is MISSING`; `'unchanged'` if `t2 is MISSING` or `eq.equal(resolved, t1)`; else
       `'updated'`.
     - **`CHANGE_COUNT`:** `1` if `t1 is MISSING`; **`0` if `t2 is MISSING`** (matching `CHANGELOG`); `0` if
       `eq.equal(resolved, t1)` else `1`.
     - **`CONFLICT_COUNT`:** `0` if unilateral or `eq.equal(t1, t2)` else `1`.
     - **`PROVENANCE`:** `1` if `t1 is MISSING`; `0` if `t2 is MISSING`; **identity-first** `0` if `resolved is t1`,
       `1` if `resolved is t2`; then `0` if `eq.equal(resolved, t1)`, `1` if `eq.equal(resolved, t2)`; else `None`.

## Future Extensions (Deferred to v1.1+)

1. **`whitespace: Literal['strip', 'collapse'] | None = None`:** Single 3-state option avoiding overlapping
   `strip_whitespace` / `collapse_whitespace` flags (documenting `re.sub` vs. `' '.join(s.split())`).
2. **`unicode_norm: Literal['NFC', 'NFKC'] | None = None`:** Must apply `normalize -> casefold -> normalize` (Unicode
   Standard D145/D146) to preserve idempotence and canonical caseless equivalence (e.g., `'\u0390'` vs. `'\u03aa\u0301'`,
   `'\u017f\u0323\u0307'` vs. `'\u1e69'`).
3. **`key_collision_policy: Literal['raise', 'bag'] = 'raise'`:** When adding `'bag'`, model unordered mappings
   uniformly as `Multiset(K x V)` (`Counter` of `(norm_k, norm_v)` entries) to avoid `MULTISET` list collisions and
   multiplicity erasure on `{'a': 1, 'A': 1}`, and forbid `ordered_mappings=True` + `'bag'`.
4. **Extended stdlib scalars & pluggable type handlers:** `Decimal` (handling `sNaN` and `'1.0'` vs. `'1.00'`),
   `Fraction`, `complex`, UTC-normalized aware vs. naive `datetime`/`date`/`time`/`timedelta`, `UUID`, and
   `Enum`/`IntEnum`/`StrEnum`, plus optional `type_handlers` / `TraversalModeRegistry` integration.
5. **Path-scoped `overrides`:** Thread optional `PathContext` + active `Equivalence` (guarded by `needs_context`) to
   support mixed atoms (`coords` ordered, `tags` as set), restricting rules inside `SET`/`MULTISET` to `ANY` wildcards
   to preserve permutation invariance.
6. **Explainability & wider `mappingtools` interop:** `eq.first_mismatch(a, b)` / `eq.explain(a, b)` returning
   `(PathContext, reason)`; EP-0005 `StopRule.diff_key(key, *, eq=None)` via a lightweight `SupportsEqual` protocol
   (avoiding circular imports); `StopRule.equivalent(eq)`; standalone `operators.distinct(..., eq=...)`.

## Backwards Compatibility

This proposal is **100% backwards-compatible**:

- `mappingtools.equivalence` is a new additive module.
- All existing `Resolver` and `DecisionMetric` enum members keep their current names, types, and behavior.
- Existing `combine()` signatures require no changes (new factories plug directly into `op` and `decision_metrics`).
- **Deliberate `STYLEGUIDE.md` note:** `STYLEGUIDE.md` recommends `math.isclose` for general float comparisons;
  `Equivalence` intentionally uses transitive `float_precision` quantization instead because `math.isclose` violates
  transitivity and cannot support hashing or canonicalization.

## How to Teach This / Documentation Plan

1. **`docs/guide/equivalence.md` (new, registered in `zensical.toml` `nav -> Guide`):**
   - Start with the 4-row **"Which Method Should I Call?"** table (`equal`, `canonicalize`, `fingerprint`,
     `fingerprint_hex`).
   - Explain the two-stage factorization, `Equivalence.STRICT` vs. `Equivalence.JSON` (and vs. `Resolver.STRICT`),
     `float_precision` quantization vs. non-transitive `isclose`, and 0-arg `HasherFactory` (`sha256`, `xxhash`,
     `blake3`).
   - Include a **"Common Pitfalls"** callout covering:
     - `Resolver.union(eq)` collects distinct **whole conflicting atoms** (NOT element-wise list union).
     - `float_precision` boundary cliffs (`1.0049999` vs. `1.0050001` at precision 2) and IEEE-754 banker's rounding
       (`round(2.5, 0) == 2.0`, `round(2.675, 2) == 2.67`).
     - `Equivalence.JSON` does **not** reject `NaN` / `±Infinity` or non-JSON Python types.
     - `StopRule.EMPTY` + `ignore_none_values=True` (`{'a': None}` is non-empty structurally yet equivalent to `{}`).
     - Shallow immutability / live-reference aliasing inside `AtomUnion` and `Resolver.strict(eq)`.
     - Bounded formatting limits / raw secret exposure caveat when `ignore_keys` hides sensitive fields on small atoms.
     - Non-JCS, non-spec-bound `FORMAT_VERSION = 1` wire format.
2. **End-to-end examples in `docs/guide/operators.md` & `docs/recipes.md`:**

   ```python
   from mappingtools.equivalence import Equivalence, SequenceMode
   from mappingtools.operators import combine
   from mappingtools.resolvers import DecisionMetric, Resolver
   from mappingtools.traversal import StopRule

   tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)

   # 1. Strict acceptance under equivalence + consistent metrics
   merged, metrics = combine(
       {'tags': ['admin', 'ops']},
       {'tags': ['OPS', 'admin']},
       stop_when=StopRule.at_key('tags'),
       op=Resolver.strict(tag_eq, keep='last'),
       decision_metrics=[
           DecisionMetric.AUDIT.with_equivalence(tag_eq),
           DecisionMetric.CONFLICT_COUNT.with_equivalence(tag_eq),
           DecisionMetric.PROVENANCE.with_equivalence(tag_eq),
       ],
   )
   # merged == {'tags': ['OPS', 'admin']}
   # metrics['AUDIT'] == {'tags': 'clean'}
   # metrics['CONFLICT_COUNT'] == {'tags': 0}
   # metrics['PROVENANCE'] == {'tags': 1}  (identity-first: tree2's exact object won)

   # 2. Union collects distinct WHOLE conflicting atoms (NOT element-wise ['admin', 'ops', 'viewer'])
   unioned = combine(
       {'tags': ['admin', 'ops']},
       {'tags': ['viewer']},
       stop_when=StopRule.at_key('tags'),
       op=Resolver.union(tag_eq),
   )
   # unioned == {'tags': AtomUnion((['admin', 'ops'], ['viewer']))}
   ```

3. **API Reference (`docs/reference.md`):** Add `::: mappingtools.equivalence` (and `::: mappingtools.resolvers`) with
   Google-style docstrings for `mkdocstrings`.

## Reference Implementation

```python
from collections import Counter
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace as dc_replace
from enum import Enum
import hashlib
import math
import reprlib
import struct
from typing import Any, ClassVar, Final, Literal, Protocol, TypeAlias

from mappingtools.typing import MISSING

FORMAT_VERSION: Final[int] = 1
_PACK_U64 = struct.Struct('>Q').pack
_PACK_F64 = struct.Struct('>d').pack
_BLAKE2B_PERSON: Final[bytes] = b'mt.eq.v1'
_REPR = reprlib.Repr()

_TAG_NONE: Final[bytes] = b'\x00'
_TAG_FALSE: Final[bytes] = b'\x01'
_TAG_TRUE: Final[bytes] = b'\x02'
_TAG_INT: Final[bytes] = b'\x03'
_TAG_FLOAT: Final[bytes] = b'\x04'
_TAG_NAN: Final[bytes] = b'\x05'
_TAG_STR: Final[bytes] = b'\x06'
_TAG_BYTES: Final[bytes] = b'\x07'
_TAG_MISSING: Final[bytes] = b'\x08'
_TAG_SEQ: Final[bytes] = b'\x10'
_TAG_MULTISET: Final[bytes] = b'\x11'
_TAG_SET: Final[bytes] = b'\x12'
_TAG_PY_SET: Final[bytes] = b'\x13'
_TAG_ATOM_UNION: Final[bytes] = b'\x14'
_TAG_NAMED_TUPLE: Final[bytes] = b'\x15'
_TAG_DICT: Final[bytes] = b'\x20'
_TAG_ODICT: Final[bytes] = b'\x21'
_TAG_ENTRY: Final[bytes] = b'\x22'
_TAG_CONTAINER_DIGEST: Final[bytes] = b'\x29'
_TAG_TYPED_CONTAINER: Final[bytes] = b'\x30'

_CANON_NONE: Final[tuple[str]] = ('none',)
_CANON_FALSE: Final[tuple[str, bool]] = ('bool', False)
_CANON_TRUE: Final[tuple[str, bool]] = ('bool', True)
_CANON_NAN: Final[tuple[str]] = ('nan',)
_CANON_MISSING: Final[tuple[str]] = ('missing',)
_ABSENT: Final[object] = object()


class SequenceMode(Enum):
    """Defines sequence order and multiplicity semantics."""

    ORDERED = 'ordered'
    MULTISET = 'multiset'
    SET = 'set'


class Hasher(Protocol):
    def update(self, data: bytes, /) -> None: ...
    def digest(self) -> bytes: ...


HasherFactory: TypeAlias = Callable[[], Hasher]


def _is_namedtuple(value: Any) -> bool:
    return isinstance(value, tuple) and isinstance(getattr(type(value), '_fields', None), tuple)


def _is_container(value: Any) -> bool:
    return isinstance(value, (Mapping, list, tuple, set, frozenset, AtomUnion))


def _type_id(value: Any) -> tuple[str, str]:
    cls = type(value)
    return (cls.__module__, cls.__qualname__)


def _encode_int(value: int) -> bytes:
    byte_len = ((value + (value < 0)).bit_length() + 8) // 8
    raw = value.to_bytes(byte_len, 'big', signed=True)
    return _TAG_INT + _PACK_U64(len(raw)) + raw


def _encode_str(value: str) -> bytes:
    raw = value.encode('utf-8')
    return _TAG_STR + _PACK_U64(len(raw)) + raw


def _format_atom(value: Any) -> str:
    return _REPR.repr(value)


def _check_bool(value: Any, name: str) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be bool, got {type(value).__name__}")


def _validate_eq(eq: Any) -> 'Equivalence':
    if not isinstance(eq, Equivalence):
        raise TypeError(f"Expected Equivalence instance, got {type(eq).__name__}")
    return eq


def _validate_keep(keep: Any) -> Literal['first', 'last']:
    if keep not in ('first', 'last'):
        raise ValueError(f"keep must be 'first' or 'last', got {keep!r}")
    return keep


@dataclass(frozen=True, slots=True, kw_only=True)
class Equivalence:
    """Declarative, immutable specification defining structural atom equivalence."""

    sequence_mode: SequenceMode = SequenceMode.ORDERED
    ordered_mappings: bool = False
    case_sensitive: bool = True
    key_case_sensitive: bool | None = None
    ignore_keys: frozenset[Any] = frozenset()
    ignore_none_values: bool = False
    strict_numeric_types: bool = True
    strict_container_types: bool = True
    float_precision: int | None = None
    normalizer: Callable[[Any], Any] | None = None

    _effective_key_case_sensitive: bool = field(init=False, repr=False, compare=False)
    _canonical_ignore_keys: frozenset[Any] = field(init=False, repr=False, compare=False)
    _has_mapping_filter: bool = field(init=False, repr=False, compare=False)
    _has_key_norm: bool = field(init=False, repr=False, compare=False)

    STRICT: ClassVar['Equivalence']
    JSON: ClassVar['Equivalence']

    def __post_init__(self) -> None:
        if not isinstance(self.sequence_mode, SequenceMode):
            raise TypeError(f"sequence_mode must be SequenceMode, got {type(self.sequence_mode).__name__}")
        _check_bool(self.ordered_mappings, 'ordered_mappings')
        _check_bool(self.case_sensitive, 'case_sensitive')
        if self.key_case_sensitive is not None:
            _check_bool(self.key_case_sensitive, 'key_case_sensitive')
        _check_bool(self.ignore_none_values, 'ignore_none_values')
        _check_bool(self.strict_numeric_types, 'strict_numeric_types')
        _check_bool(self.strict_container_types, 'strict_container_types')

        if self.float_precision is not None:
            if isinstance(self.float_precision, bool) or not isinstance(self.float_precision, int):
                raise TypeError(
                    f"float_precision must be int or None (not bool), got {type(self.float_precision).__name__}"
                )
            if self.float_precision < 0:
                raise ValueError(f"float_precision must be >= 0, got {self.float_precision}")

        if self.normalizer is not None and not callable(self.normalizer):
            raise TypeError(f"normalizer must be callable or None, got {type(self.normalizer).__name__}")

        if isinstance(self.ignore_keys, (str, bytes, bytearray)):
            raise TypeError('ignore_keys must be a non-string iterable of keys, not str/bytes.')
        if not isinstance(self.ignore_keys, Iterable):
            raise TypeError(f"ignore_keys must be iterable, got {type(self.ignore_keys).__name__}")
        frozen_keys = self.ignore_keys if isinstance(self.ignore_keys, frozenset) else frozenset(self.ignore_keys)
        object.__setattr__(self, 'ignore_keys', frozen_keys)

        eff_key_cs = self.case_sensitive if self.key_case_sensitive is None else self.key_case_sensitive
        object.__setattr__(self, '_effective_key_case_sensitive', eff_key_cs)
        object.__setattr__(self, '_canonical_ignore_keys', frozenset())
        object.__setattr__(self, '_has_mapping_filter', bool(frozen_keys) or self.ignore_none_values)
        object.__setattr__(
            self,
            '_has_key_norm',
            (not eff_key_cs)
            or (not self.strict_numeric_types)
            or (self.float_precision is not None)
            or (self.normalizer is not None),
        )
        if frozen_keys:
            canon_ignored = frozenset(
                self._canon_node(k, eff_key_cs, set(), {}) for k in frozen_keys
            )
            object.__setattr__(self, '_canonical_ignore_keys', canon_ignored)

    def replace(self, **changes: Any) -> 'Equivalence':
        """Return a new Equivalence with the specified fields replaced."""
        return dc_replace(self, **changes)

    def _normalize_float(self, value: float) -> tuple[Any, ...]:
        if math.isnan(value):
            return _CANON_NAN
        if math.isinf(value):
            return ('float', value)
        if self.float_precision is not None:
            value = round(value, self.float_precision)
        if value == 0.0:
            value = 0.0
        if not self.strict_numeric_types and value.is_integer():
            return ('int', int(value))
        return ('float', value)

    def _apply_normalizer(self, raw: Any, ancestors: set[int]) -> tuple[Any, bool]:
        if self.normalizer is None:
            return raw, False
        node = self.normalizer(raw)
        if node is not raw and _is_container(node):
            nid = id(node)
            if nid in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            ancestors.add(nid)
            return node, True
        return node, False

    def _canon_node(
        self,
        raw: Any,
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        raw_is_container = _is_container(raw)
        memo_key = (id(raw), active_cs)
        if raw_is_container:
            if memo_key[0] in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get(memo_key)
            if cached is not None:
                return cached
            ancestors.add(memo_key[0])

        added_norm_id: int | None = None
        try:
            node, added_norm = self._apply_normalizer(raw, ancestors)
            if added_norm:
                added_norm_id = id(node)
            result = self._canon_dispatch(node, active_cs, ancestors, memo)
        finally:
            if added_norm_id is not None:
                ancestors.discard(added_norm_id)
            if raw_is_container:
                ancestors.discard(memo_key[0])

        if raw_is_container:
            memo[memo_key] = result
        return result

    def _canon_dispatch(
        self,
        node: Any,
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        if node is None:
            return _CANON_NONE
        if node is MISSING:
            return _CANON_MISSING
        t = type(node)
        if t is bool:
            return _CANON_TRUE if node else _CANON_FALSE
        if t is int:
            return ('int', node)
        if t is float:
            return self._normalize_float(node)
        if t is str:
            return ('str', node if active_cs else node.casefold())
        if t is bytes or t is bytearray:
            return ('bytes', bytes(node))
        if isinstance(node, AtomUnion):
            items = frozenset(self._canon_node(v, active_cs, ancestors, memo) for v in node)
            return ('atom_union', items)
        if _is_namedtuple(node):
            items = tuple(self._canon_node(v, active_cs, ancestors, memo) for v in node)
            return ('namedtuple', _type_id(node), items)
        if isinstance(node, (list, tuple)):
            items = [self._canon_node(v, active_cs, ancestors, memo) for v in node]
            if self.sequence_mode is SequenceMode.ORDERED:
                inner: tuple[Any, ...] = ('seq', tuple(items))
            elif self.sequence_mode is SequenceMode.MULTISET:
                inner = ('multiset', frozenset(Counter(items).items()))
            else:
                inner = ('set', frozenset(items))
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        if isinstance(node, (set, frozenset)):
            inner = ('py_set', frozenset(self._canon_node(v, active_cs, ancestors, memo) for v in node))
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        if isinstance(node, Mapping):
            seen_keys: set[tuple[Any, ...]] = set()
            entries: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
            for raw_k, raw_v in node.items():
                ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, memo)
                if ck in self._canonical_ignore_keys:
                    continue
                cv = self._canon_node(raw_v, active_cs, ancestors, memo)
                if self.ignore_none_values and cv is _CANON_NONE:
                    continue
                if ck in seen_keys:
                    raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
                seen_keys.add(ck)
                entries.append((ck, cv))
            inner = ('odict', tuple(entries)) if self.ordered_mappings else ('dict', frozenset(entries))
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        raise TypeError(f"Unsupported type for Equivalence: {t.__name__}; pass a normalizer= to project it.")

    def canonicalize(self, value: Any) -> tuple[Any, ...]:
        """Return an exact, immutable, hashable canonical tuple with 0% collision risk."""
        return self._canon_node(value, self.case_sensitive, set(), {})

    def _resolve_hasher_factory(
        self,
        digest_size: int | None,
        hasher: HasherFactory | None,
    ) -> HasherFactory:
        if hasher is not None:
            if digest_size is not None:
                raise ValueError('Cannot specify digest_size together with a custom hasher factory.')
            if not callable(hasher):
                raise TypeError(f"hasher must be callable or None, got {type(hasher).__name__}")
            return hasher
        size = 32 if digest_size is None else digest_size
        if isinstance(size, bool) or not isinstance(size, int):
            raise TypeError(f"digest_size must be int or None (not bool), got {type(size).__name__}")
        if not (1 <= size <= 64):
            raise ValueError(f"digest_size must be between 1 and 64, got {size}")
        return lambda: hashlib.blake2b(digest_size=size, person=_BLAKE2B_PERSON)

    def _hash_scalar_or_container(
        self,
        raw: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        out: Callable[[bytes], None],
    ) -> bool:
        """Write TLV frame via out(). Return False if an unordered element digest was emitted."""
        raw_is_container = _is_container(raw)
        memo_key = (id(raw), active_cs)
        if raw_is_container:
            if memo_key[0] in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get(memo_key)
            if cached is not None:
                out(_TAG_CONTAINER_DIGEST + cached)
                return False
            ancestors.add(memo_key[0])

        added_norm_id: int | None = None
        try:
            node, added_norm = self._apply_normalizer(raw, ancestors)
            if added_norm:
                added_norm_id = id(node)
            if node is None:
                out(_TAG_NONE)
                return True
            if node is MISSING:
                out(_TAG_MISSING)
                return True
            t = type(node)
            if t is bool:
                out(_TAG_TRUE if node else _TAG_FALSE)
                return True
            if t is int:
                out(_encode_int(node))
                return True
            if t is float:
                canon_f = self._normalize_float(node)
                if canon_f is _CANON_NAN:
                    out(_TAG_NAN)
                elif canon_f[0] == 'int':
                    out(_encode_int(canon_f[1]))
                else:
                    out(_TAG_FLOAT + _PACK_F64(canon_f[1]))
                return True
            if t is str:
                out(_encode_str(node if active_cs else node.casefold()))
                return True
            if t is bytes or t is bytearray:
                raw_b = bytes(node)
                out(_TAG_BYTES + _PACK_U64(len(raw_b)) + raw_b)
                return True
            if not _is_container(node):
                raise TypeError(f"Unsupported type for Equivalence: {t.__name__}; pass a normalizer= to project it.")

            h = factory()
            self._write_container(node, active_cs, factory, ancestors, memo, canon_memo, h.update)
            digest = h.digest()
        finally:
            if added_norm_id is not None:
                ancestors.discard(added_norm_id)
            if raw_is_container:
                ancestors.discard(memo_key[0])

        if raw_is_container:
            memo[memo_key] = digest
        out(_TAG_CONTAINER_DIGEST + digest)
        return False

    def _write_container(
        self,
        node: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        write: Callable[[bytes], None],
    ) -> None:
        if isinstance(node, AtomUnion):
            digests = sorted(
                {self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node}
            )
            write(_TAG_ATOM_UNION + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if _is_namedtuple(node):
            mod, qual = _type_id(node)
            write(_TAG_NAMED_TUPLE + _encode_str(mod) + _encode_str(qual) + _PACK_U64(len(node)))
            for v in node:
                self._hash_scalar_or_container(v, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        if isinstance(node, (list, tuple)):
            if self.strict_container_types:
                mod, qual = _type_id(node)
                write(_TAG_TYPED_CONTAINER + _encode_str(mod) + _encode_str(qual))
            if self.sequence_mode is SequenceMode.ORDERED:
                write(_TAG_SEQ + _PACK_U64(len(node)))
                for v in node:
                    self._hash_scalar_or_container(v, active_cs, factory, ancestors, memo, canon_memo, write)
                return
            child_digests = [self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node]
            if self.sequence_mode is SequenceMode.SET:
                child_digests = sorted(set(child_digests))
                tag = _TAG_SET
            else:
                child_digests.sort()
                tag = _TAG_MULTISET
            write(tag + _PACK_U64(len(child_digests)))
            for d in child_digests:
                write(d)
            return
        if isinstance(node, (set, frozenset)):
            if self.strict_container_types:
                mod, qual = _type_id(node)
                write(_TAG_TYPED_CONTAINER + _encode_str(mod) + _encode_str(qual))
            digests = sorted(
                {self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node}
            )
            write(_TAG_PY_SET + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if isinstance(node, Mapping):
            if self.strict_container_types:
                mod, qual = _type_id(node)
                write(_TAG_TYPED_CONTAINER + _encode_str(mod) + _encode_str(qual))
            seen_exact: set[bytes] = set()
            seen_canon: set[tuple[Any, ...]] = set()
            entries: list[tuple[bytes, bytes | None, Any]] = []
            for raw_k, raw_v in node.items():
                k_buf = bytearray()
                exact = self._hash_scalar_or_container(
                    raw_k, self._effective_key_case_sensitive, factory, ancestors, memo, canon_memo, k_buf.extend
                )
                k_bytes = bytes(k_buf)
                if self._canonical_ignore_keys:
                    ck = self._canon_node(raw_k, self._effective_key_case_sensitive, set(), canon_memo)
                    if ck in self._canonical_ignore_keys:
                        continue
                else:
                    ck = None
                v_buf = bytearray() if self.ignore_none_values else None
                if v_buf is not None:
                    self._hash_scalar_or_container(
                        raw_v, active_cs, factory, ancestors, memo, canon_memo, v_buf.extend
                    )
                    if v_buf == _TAG_NONE:
                        continue
                if exact:
                    if k_bytes in seen_exact:
                        raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
                    seen_exact.add(k_bytes)
                else:
                    if ck is None:
                        ck = self._canon_node(raw_k, self._effective_key_case_sensitive, set(), canon_memo)
                    if ck in seen_canon:
                        raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
                    seen_canon.add(ck)
                entries.append((k_bytes, bytes(v_buf) if v_buf is not None else None, raw_v))
            if self.ordered_mappings:
                write(_TAG_ODICT + _PACK_U64(len(entries)))
            else:
                entries.sort(key=lambda e: e[0])
                write(_TAG_DICT + _PACK_U64(len(entries)))
            for k_bytes, v_bytes, raw_v in entries:
                write(_TAG_ENTRY + k_bytes)
                if v_bytes is not None:
                    write(v_bytes)
                else:
                    self._hash_scalar_or_container(raw_v, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        raise TypeError(f"Unsupported type for Equivalence: {type(node).__name__}; pass a normalizer= to project it.")

    def _child_digest(
        self,
        raw: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bytes:
        h = factory()
        self._hash_scalar_or_container(raw, active_cs, factory, ancestors, memo, canon_memo, h.update)
        return h.digest()

    def fingerprint(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> bytes:
        """Return a deterministic, versioned streaming TLV digest."""
        factory = self._resolve_hasher_factory(digest_size, hasher)
        h = factory()
        self._hash_scalar_or_container(value, self.case_sensitive, factory, set(), {}, {}, h.update)
        return h.digest()

    def fingerprint_hex(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> str:
        """Return fingerprint() encoded as a lowercase hexadecimal string."""
        return self.fingerprint(value, digest_size=digest_size, hasher=hasher).hex()

    def _eq_nodes(
        self,
        raw_l: Any,
        raw_r: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bool:
        l_is_c = _is_container(raw_l)
        r_is_c = _is_container(raw_r)
        if l_is_c and id(raw_l) in anc_l:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if r_is_c and id(raw_r) in anc_r:
            raise ValueError('Circular reference detected during equivalence evaluation')
        mkey = (id(raw_l), id(raw_r), active_cs)
        if l_is_c and r_is_c:
            cached = eq_memo.get(mkey)
            if cached is not None:
                return cached
        if l_is_c:
            anc_l.add(id(raw_l))
        if r_is_c:
            anc_r.add(id(raw_r))
        nl_id: int | None = None
        nr_id: int | None = None
        try:
            left, added_l = self._apply_normalizer(raw_l, anc_l)
            if added_l:
                nl_id = id(left)
            right, added_r = self._apply_normalizer(raw_r, anc_r)
            if added_r:
                nr_id = id(right)
            res = self._eq_dispatch(left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo)
        finally:
            if nl_id is not None:
                anc_l.discard(nl_id)
            if nr_id is not None:
                anc_r.discard(nr_id)
            if l_is_c:
                anc_l.discard(id(raw_l))
            if r_is_c:
                anc_r.discard(id(raw_r))
        if l_is_c and r_is_c:
            eq_memo[mkey] = res
        return res

    def _eq_dispatch(
        self,
        left: Any,
        right: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bool:
        if left is None or right is None:
            return left is None and right is None
        if left is MISSING or right is MISSING:
            return left is MISSING and right is MISSING
        tl, tr = type(left), type(right)
        if tl is bool or tr is bool:
            return tl is bool and tr is bool and left is right
        if tl is int and tr is int:
            return left == right
        if (tl is float or tr is float) and tl in (int, float) and tr in (int, float):
            if self.strict_numeric_types and tl is not tr:
                return False
            cl = ('int', left) if tl is int else self._normalize_float(left)
            cr = ('int', right) if tr is int else self._normalize_float(right)
            return cl == cr
        if tl is str or tr is str:
            if tl is not str or tr is not str:
                return False
            return left == right if active_cs else left.casefold() == right.casefold()
        if tl in (bytes, bytearray) or tr in (bytes, bytearray):
            return tl in (bytes, bytearray) and tr in (bytes, bytearray) and bytes(left) == bytes(right)
        if isinstance(left, AtomUnion) or isinstance(right, AtomUnion):
            if not (isinstance(left, AtomUnion) and isinstance(right, AtomUnion)):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
            return sl == sr
        l_nt, r_nt = _is_namedtuple(left), _is_namedtuple(right)
        if l_nt or r_nt:
            if not (l_nt and r_nt and _type_id(left) == _type_id(right) and len(left) == len(right)):
                return False
            return all(
                self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                for a, b in zip(left, right, strict=True)
            )
        if isinstance(left, (list, tuple)) or isinstance(right, (list, tuple)):
            if not (isinstance(left, (list, tuple)) and isinstance(right, (list, tuple))):
                return False
            if self.strict_container_types and tl is not tr:
                return False
            if self.sequence_mode is SequenceMode.ORDERED:
                return len(left) == len(right) and all(
                    self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                    for a, b in zip(left, right, strict=True)
                )
            if self.sequence_mode is SequenceMode.MULTISET:
                if len(left) != len(right):
                    return False
                cl = Counter(self._canon_node(v, active_cs, anc_l, canon_memo) for v in left)
                cr = Counter(self._canon_node(v, active_cs, anc_r, canon_memo) for v in right)
                return cl == cr
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
            return sl == sr
        if isinstance(left, (set, frozenset)) or isinstance(right, (set, frozenset)):
            if not (isinstance(left, (set, frozenset)) and isinstance(right, (set, frozenset))):
                return False
            if self.strict_container_types and tl is not tr:
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
            return sl == sr
        if isinstance(left, Mapping) or isinstance(right, Mapping):
            if not (isinstance(left, Mapping) and isinstance(right, Mapping)):
                return False
            if self.strict_container_types and tl is not tr:
                return False
            if (
                not self.ordered_mappings
                and not self._has_mapping_filter
                and not self._has_key_norm
                and all(type(k) is str for k in left)
                and all(type(k) is str for k in right)
            ):
                if len(left) != len(right):
                    return False
                for k, lv in left.items():
                    rv = right.get(k, _ABSENT)
                    if rv is _ABSENT:
                        return False
                    if not self._eq_nodes(lv, rv, active_cs, anc_l, anc_r, eq_memo, canon_memo):
                        return False
                return True
            ml = self._prepare_mapping(left, active_cs, anc_l, canon_memo)
            mr = self._prepare_mapping(right, active_cs, anc_r, canon_memo)
            if len(ml) != len(mr):
                return False
            if self.ordered_mappings:
                return all(
                    kl == kr and self._eq_nodes(vl, vr, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                    for (kl, vl), (kr, vr) in zip(ml, mr, strict=True)
                )
            dl, dr = dict(ml), dict(mr)
            if dl.keys() != dr.keys():
                return False
            return all(
                self._eq_nodes(vl, dr[k], active_cs, anc_l, anc_r, eq_memo, canon_memo)
                for k, vl in dl.items()
            )
        raise TypeError(f"Unsupported type for Equivalence: {tl.__name__}; pass a normalizer= to project it.")

    def _prepare_mapping(
        self,
        mapping: Mapping[Any, Any],
        active_cs: bool,
        ancestors: set[int],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> list[tuple[tuple[Any, ...], Any]]:
        seen: set[tuple[Any, ...]] = set()
        out: list[tuple[tuple[Any, ...], Any]] = []
        for raw_k, raw_v in mapping.items():
            ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, canon_memo)
            if ck in self._canonical_ignore_keys:
                continue
            if self.ignore_none_values:
                norm_v, added = self._apply_normalizer(raw_v, ancestors)
                if added:
                    ancestors.discard(id(norm_v))
                if norm_v is None:
                    continue
            if ck in seen:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen.add(ck)
            out.append((ck, raw_v))
        return out

    def equal(self, left: Any, right: Any) -> bool:
        """Short-circuiting structural equality with 0% collision risk."""
        return self._eq_nodes(left, right, self.case_sensitive, set(), set(), {}, {})


Equivalence.STRICT = Equivalence()
Equivalence.JSON = Equivalence(strict_numeric_types=False, strict_container_types=False)


class AtomUnion(Collection[Any]):
    """Immutable-interface, slotted union of distinct equivalence classes (not a tuple)."""

    __slots__ = ('_entries', '_eq')
    __hash__ = None  # type: ignore[assignment]

    def __init__(self, entries: dict[tuple[Any, ...], Any], eq: Equivalence) -> None:
        self._entries = entries
        self._eq = eq

    def __iter__(self) -> Iterator[Any]:
        return iter(self._entries.values())

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, item: object) -> bool:
        return self._eq.canonicalize(item) in self._entries

    def __eq__(self, other: object) -> bool:
        if type(other) is not AtomUnion:
            return NotImplemented
        if len(self._entries) != len(other._entries):
            return False
        strict = Equivalence.STRICT
        return Counter(strict.canonicalize(v) for v in self._entries.values()) == Counter(
            strict.canonicalize(v) for v in other._entries.values()
        )

    def __repr__(self) -> str:
        return f"AtomUnion({_REPR.repr(tuple(self._entries.values()))})"


@dataclass(frozen=True, slots=True)
class BoundDecisionMetric:
    """DecisionMetric bound to an Equivalence relation, preserving name and .of() parity."""

    name: str
    operator: Callable[[Any, Any, Any], Any]

    @property
    def __name__(self) -> str:
        return self.name

    def __call__(self, t1: Any, t2: Any, resolved: Any) -> Any:
        return self.operator(t1, t2, resolved)

    def of(self, combined_tree: Any, side: int) -> Any:
        from mappingtools.resolvers import DecisionMetric

        return DecisionMetric.calculate(combined_tree, side, self.operator)


def _strict_with_eq(eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Callable[[Any, Any], Any]:
    _validate_eq(eq)
    _validate_keep(keep)

    def resolve(first: Any, last: Any) -> Any:
        if eq.equal(first, last):
            return first if keep == 'first' else last
        raise ValueError(
            f"Strict conflict detected at atom. Old: {_format_atom(first)}, New: {_format_atom(last)}"
        )

    return resolve


def _union_with_eq(
    eq: Equivalence,
    *,
    keep: Literal['first', 'last'] = 'first',
) -> Callable[[Any, Any], AtomUnion]:
    _validate_eq(eq)
    _validate_keep(keep)

    def resolve(first: Any, last: Any) -> AtomUnion:
        if isinstance(first, AtomUnion) and first._eq == eq:
            merged = dict(first._entries)
        elif isinstance(first, AtomUnion):
            merged = {eq.canonicalize(v): v for v in first}
        else:
            merged = {eq.canonicalize(first): first}

        if isinstance(last, AtomUnion) and last._eq == eq:
            last_items: Iterable[tuple[tuple[Any, ...], Any]] = last._entries.items()
        elif isinstance(last, AtomUnion):
            last_items = ((eq.canonicalize(v), v) for v in last)
        else:
            last_items = ((eq.canonicalize(last), last),)

        for key, item in last_items:
            if key not in merged or keep == 'last':
                merged[key] = item
        return AtomUnion(merged, eq)

    return resolve


def _metric_with_eq(metric_name: str, eq: Equivalence, *, name: str | None = None) -> BoundDecisionMetric:
    _validate_eq(eq)
    resolved_name = metric_name if name is None else name
    if not isinstance(resolved_name, str) or not resolved_name:
        raise ValueError('name must be a non-empty str.')

    if metric_name == 'AUDIT':
        def op(t1: Any, t2: Any, resolved: Any) -> str:
            if t1 is MISSING or t2 is MISSING or eq.equal(t1, t2):
                return 'clean'
            return f"conflict: `{_format_atom(t1)}` vs `{_format_atom(t2)}` -> `{_format_atom(resolved)}`"
    elif metric_name == 'CHANGELOG':
        def op(t1: Any, t2: Any, resolved: Any) -> str:
            if t1 is MISSING:
                return 'added'
            if t2 is MISSING or eq.equal(resolved, t1):
                return 'unchanged'
            return 'updated'
    elif metric_name == 'CHANGE_COUNT':
        def op(t1: Any, t2: Any, resolved: Any) -> int:
            if t1 is MISSING:
                return 1
            if t2 is MISSING:
                return 0
            return 0 if eq.equal(resolved, t1) else 1
    elif metric_name == 'CONFLICT_COUNT':
        def op(t1: Any, t2: Any, _resolved: Any) -> int:
            if t1 is MISSING or t2 is MISSING:
                return 0
            return 0 if eq.equal(t1, t2) else 1
    elif metric_name == 'PROVENANCE':
        def op(t1: Any, t2: Any, resolved: Any) -> int | None:
            if t1 is MISSING:
                return 1
            if t2 is MISSING:
                return 0
            if resolved is t1:
                return 0
            if resolved is t2:
                return 1
            if eq.equal(resolved, t1):
                return 0
            if eq.equal(resolved, t2):
                return 1
            return None
    else:
        raise ValueError(f"Unsupported DecisionMetric: {metric_name}")

    return BoundDecisionMetric(resolved_name, op)
```

Minimum adversarial test matrix (Popper / Russell / Golem / Shannon):

- **Oracle invariant (`equal(a, b) == (canonicalize(a) == canonicalize(b)) == (fingerprint(a) == fingerprint(b))`):**
  Verify across `True`/`1`/`1.0`, `-0.0`/`+0.0`/`0`, `float('nan')`/`float('-nan')`, `+inf`/`-inf`, `float_precision=2`
  (`-0.0001` vs. `+0.0001`, `1.001` vs. `1` under `strict_numeric_types=False`, banker's rounding `2.5`/`3.5`,
  `2.675`), huge ints (`10**5000`, `-10**5000`, `2**53` vs. `2**53 + 1`), `bytes`/`bytearray`, `set`/`frozenset`
  (`frozenset({True}) != frozenset({1})`), `NamedTuple` vs. `list`/`tuple`, `MISSING`, and `AtomUnion`.
- **Presets & validation:** `Equivalence` rejects positional args (`kw_only=True`), `Equivalence.STRICT` distinguishes
  `[1, 2]` vs. `(1, 2)` and `dict` vs. `OrderedDict`, `Equivalence.JSON` unifies `1`/`1.0` and `list`/`tuple` while
  keeping `True != 1`, `eq.replace(...)`, invalid `sequence_mode`, `float_precision=True`/`-1`, `ignore_keys='id'`,
  non-callable `normalizer`.
- **Mappings & keys:** `ignore_keys={'Updated_At', 1}` with `key_case_sensitive=False` ignores `'updated_at'` while
  keeping `True` and `1.0`; `ignore_none_values=True` drops `None` from dicts and keeps `None` in lists; duplicate
  normalized key raises `ValueError`; `strict_container_types=True` with `collections.OrderedDict` (>16-byte class
  name) succeeds in `fingerprint()` with no `blake2b` `person` error; `defaultdict` passed to `equal()` stays unmutated.
- **Safety & containment:** Pure `normalizer=lambda x: dict(x)` (no `RecursionError`), `normalizer` returning `None`
  inside dict with `ignore_none_values=True`, 50-level diamond DAG finishes in milliseconds with identical digest to an
  unrolled tree, genuine cycle raises `ValueError`, unsupported type (`Decimal('1.0')`) raises `TypeError` across all
  methods, `reprlib`-bounded formatting on large conflicting atoms.
- **Hashing & `HasherFactory`:** `fingerprint_hex() == fingerprint().hex()`, `hasher=hashlib.sha256` directly (no
  lambda), `digest_size=16`, `digest_size=True` (`TypeError`), `digest_size=0`/`65` (`ValueError`),
  `digest_size=16` + `hasher=hashlib.sha256` (`ValueError`), golden v1 digest vectors locked for regression.
- **`AtomUnion`, `Resolver` & `BoundDecisionMetric`:** `not isinstance(u, tuple)`, `u != (1, 2)`, `u != [1, 2]`,
  commutativity on distinct atoms, `Resolver.ALL` does not flatten `AtomUnion`, `x in u` equivalence-aware,
  `reduce()` reuses `_entries` when `_eq == eq`, `Resolver.strict(eq, keep='first'/'last')`, invalid `keep`
  (`ValueError`), all 5 `DecisionMetric.<MEMBER>.with_equivalence(eq)` preserve uppercase keys in one `combine()` call
  without overwriting, custom `name=`, `.of(...)`, identity-first `PROVENANCE` (`'Alice'` vs. `'alice'` with
  `Resolver.LAST` returns `1`), and unilateral `CHANGE_COUNT` returning `0` when `t2 is MISSING`.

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
   `('multiset', frozenset(Counter(items).items()))`.
7. **Single `strict_types` boolean:** Conflates `bool`-vs-`int` with `int`-vs-`float`; `bool` separation is now
   hardwired and `strict_numeric_types` controls only `int`-vs-`float`.
8. **`AtomUnion(tuple)` subclassing:** Causes `AtomUnion((1, 2)) == [1, 2]` under `Equivalence.JSON`, gets flattened by
   `Resolver.ALL`, leaks plain-JSON-array serialization, breaks commutativity on distinct atoms, and forbids `__slots__`
   (blocking the $O(M)$ `reduce()` key cache).
9. **`nan_equals_nan=False`, `strict_bool=False`, and `canonicalize_neg_zero=False` toggles:** Break reflexivity,
   create `-0.0`/`0` oracle violations, and add complex interaction matrices for modes nobody wants in structural
   equivalence.
10. **Per-node `blake2b(person=tag)` instantiation & `Callable[[bytes], Hasher]`:** 2.4×–3.25× slower, crashes on
    >16-byte class names (`PERSON_SIZE == 16`), suffers zero-pad collisions (`b'A' == b'A\x00'`), and breaks direct
    `hashlib.sha256` / `xxhash` / `blake3` pluggability.
11. **Five duplicated `DecisionMetric.<name>(eq)` `@classmethod` factories:** Doubles `DecisionMetric`'s API surface
    when all 5 members share the exact same `(eq, *, name=None)` parameterization.
12. **`id()`-based `normalizer` re-entry loop & `equal()` `fingerprint()` fallback:** `id()` re-entry infinitely
    recurses on pure `dict(x)` normalizers; falling back to `fingerprint()` on unhashable unknown objects is
    contradictory and breaks `equal()`'s 0%-collision contract.
13. **Unilateral container cloning inside EP-0006:** Orthogonal `operators.combine()` concern already settled as
    copy-free live references in [EP-0005](EP-0005-controlled-descent-combine.md).

## Open Questions

All initial open questions were resolved unanimously (8–0) by the MappingTools Council review:

- [x] **`Resolver.union(eq=...)` container type:** **Resolved — Dedicated frozen, slotted `AtomUnion(Collection)`.**
  Replaces `AtomUnion(tuple)`, caching `(_entries, _eq)` for $O(M)$ `reduce()` and $O(1)$ equivalence-aware `in`.
- [x] **Default `fingerprint()` digest size:** **Resolved — Keep `32` bytes (256-bit).** Zero BLAKE2b CPU penalty,
  minimal CPython RAM difference (`65 B` vs. `49 B`), matches `sha256`/`blake3`; `digest_size=16` remains opt-in.
- [x] **Unilateral container cloning:** **Resolved — Out of scope for EP-0006.** Keep `combine()` copy-free by default
  per [EP-0005](EP-0005-controlled-descent-combine.md); callers needing mutation isolation copy explicitly.

## Change Log

* **2026-12-25:**
    * Implemented on branch `feat/structural-equivalence`: added `mappingtools.equivalence` (`FORMAT_VERSION=1`,
      `SequenceMode`, `Hasher`, `HasherFactory`, `Equivalence`), extended `mappingtools.resolvers` with `AtomUnion`,
      `BoundDecisionMetric`, `Resolver.strict()`, `Resolver.union()`, and `DecisionMetric.with_equivalence()`, added
      the adversarial test matrix with independently derived golden v1 digest vectors, and updated documentation.
    * Promoted `Accepted` → `Implemented`.
    * Incorporated full 8-member MappingTools Council review and settled Architect decisions:
      * Trimmed `Equivalence` to lean v1 (10 fields, `kw_only=True`, 1 enum `SequenceMode`), hardwiring `bool` distinct
        from `int`/`float`, `-0.0 -> +0.0`, `NaN == NaN`, and `RAISE` on key collisions; defaulted
        `strict_container_types=True` (`STRICT` vs. `JSON`), `key_case_sensitive=None` (inherits `case_sensitive`),
        and added `replace()`, eager `__post_init__` validation, and precomputed `_canonical_ignore_keys`.
      * Kept `fingerprint()` and harmonized hex twin to `fingerprint_hex()` (4 symmetric verbs: `equal`, `canonicalize`,
        `fingerprint`, `fingerprint_hex`); published complete `FORMAT_VERSION = 1` streaming TLV wire spec with
        per-container Merkle digests, 0-arg `HasherFactory`, fixed `person=b'mt.eq.v1'`, and minimal signed
        `int.to_bytes`.
      * Defined explicit fail-closed v1 Python type domain (`set`/`frozenset`, `bytes`/`bytearray`, `±inf`, `NamedTuple`,
        `AtomUnion`, `MISSING`), container-only cycle guard + call-scoped DAG memoization, single-shot top-down
        `normalizer`, and safe `equal()` short-circuits (dropping the `fingerprint()` fallback).
      * Replaced `AtomUnion(tuple)` with standalone slotted `AtomUnion(Collection)` caching `(_entries, _eq)`, added
        `keep=` symmetry to `Resolver.strict(eq, *, keep='first')`, fixed `Resolver.union()` return annotation, and
        replaced 5 duplicated `DecisionMetric` factories with `DecisionMetric.with_equivalence(eq, *, name=None)`
        returning `BoundDecisionMetric` (fixing the `'metric'` overwrite bug, preserving `.of()`, identity-first
        `PROVENANCE`, and unilateral `CHANGE_COUNT`).
      * Added complete executable Reference Implementation, end-to-end EP-0005 examples, Future Extensions (v1.1+),
        expanded adversarial testing matrix, and resolved all 3 Open Questions.
    * Promoted `Draft` → `Review` → `Accepted` following the 8-member MappingTools Council review and Architect sign-off.
* **2026-12-23:**
    * Initial Draft synthesized from [EXP-0001](../explorations/EXP-0001-controlled-combine/index.md).
