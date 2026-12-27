---
icon: lucide/fingerprint
---

# Equivalence & Fingerprinting

!!! Abstract
    `mappingtools.equivalence` provides a declarative, immutable `Equivalence` specification for structural equality,
    exact canonical keys, and versioned streaming TLV fingerprints.

## Which Method Should I Call?

| Method | Return | Best For | Collision Risk |
| :--- | :--- | :--- | :--- |
| `eq.equal(a, b)` | `bool` | Pairwise comparison (short-circuits, zero digest allocation) | 0% |
| `eq.canonicalize(x)` | `tuple[Any, ...]` | Exact in-memory `dict`/`set` keys and test oracles | 0% |
| `eq.fingerprint(x, *, digest_size=None, hasher=None)` | `bytes` | Compact fixed-width binary digests and content caches | $\le 2^{-128}$ (32 B default) |
| `eq.fingerprint_hex(x, *, digest_size=None, hasher=None)` | `str` | Hex strings for JSON, logs, Redis, or SQL keys | $\le 2^{-128}$ (32 B default) |

## Two-Stage Factorization

Every method shares the same normalization pipeline followed by encoding/hashing:

$$\text{Atom } A \xrightarrow{\ \pi_{\text{spec}}\ \text{(Normalization)}\ } \text{Canonical Form} \xrightarrow{\ H_{\text{alg}}\ \text{(Versioned Streaming TLV)}\ } \text{Fingerprint}$$

All three core checks obey the universal equivalence invariant across supported values (up to cryptographic collision
resistance for `fingerprint()`):

$$\text{eq.equal}(a, b) \iff \text{eq.canonicalize}(a) == \text{eq.canonicalize}(b) \iff \text{eq.fingerprint}(a) == \text{eq.fingerprint}(b)$$

Hardwired invariants guarantee every `Equivalence` instance is reflexive, symmetric, and transitive:

- `bool` is always distinct from `int` and `float` (`True != 1`, `False != 0`, `True != 1.0`).
- `-0.0` always canonicalizes to `+0.0` (after optional `float_precision` rounding).
- `NaN` always matches `NaN` (all NaN bit patterns collapse to one sentinel).
- Duplicate normalized mapping keys always raise `ValueError`.

## Presets & Configuration

- `Equivalence.STRICT` (`Equivalence()`): strict numeric and container types (`1 != 1.0`, `[1, 2] != (1, 2)`,
  `dict != OrderedDict`), unordered mappings, ordered sequences, case-sensitive. Unlike baseline `Resolver.STRICT`
  (which uses Python `type(a) is type(b) and a == b`), `Equivalence.STRICT` treats `NaN == NaN`, enforces recursive
  type strictness inside nested containers (`{'a': True}` vs. `{'a': 1}`), and fails closed with `TypeError` on
  unsupported types (both treat `-0.0 == +0.0`).
- `Equivalence.JSON` (`Equivalence(strict_numeric_types=False, strict_container_types=False)`): models JSON *value*
  equivalence (`1 == 1.0`, `list == tuple`, `dict == OrderedDict`) while keeping `bool` distinct from `int`/`float`.
- Use `eq.replace(**changes)` to derive variants from `STRICT` or `JSON`.
- `float_precision` uses transitive IEEE-754 banker's rounding (`round(v, precision)`) rather than non-transitive
  `math.isclose`, so values can be consistently hashed and canonicalized.

### Configuration Options & Supported Types

| Option | Default | Effect |
| :--- | :--- | :--- |
| `sequence_mode` | `SequenceMode.ORDERED` | `ORDERED` (order & duplicates), `MULTISET` (ignore order, keep duplicates), or `SET` (ignore order & duplicates). Applies to `list` and plain `tuple`. |
| `ordered_mappings` | `False` | When `True`, mapping entry order participates in equality and digests. |
| `case_sensitive` | `True` | When `False`, `str` values are normalized via `str.casefold()`. |
| `key_case_sensitive` | `None` | Override for mapping keys; `None` inherits `case_sensitive`. |
| `ignore_keys` | `()` | Non-`str`/`bytes` iterable of mapping keys to ignore, normalized in key context without Python `bool`/`int` conflation. |
| `ignore_none_values` | `False` | Drop mapping entries whose post-`normalizer` value is `None` (`list` elements are unaffected). |
| `strict_numeric_types` | `True` | When `False`, finite integral `float` values unify with equal `int` values (never `bool`). |
| `strict_container_types` | `True` | When `False`, container kinds ignore subclass/concrete type (`list == tuple`, `dict == OrderedDict`). |
| `float_precision` | `None` | Non-negative `int` decimal precision using `round(v, precision)`. |
| `normalizer` | `None` | Pure, deterministic, non-mutating callable invoked at most once per visited node on entry. |

**Supported built-in types (fail-closed):** `None`, `bool`, `int`, `float`, `str`, `bytes`, `bytearray`, `MISSING`,
any `Mapping`, `list`, `tuple`, `NamedTuple` (always preserves field order and type id), `set`, `frozenset`, and
`AtomUnion`. Any other type (for example `Decimal`, `Enum`, `datetime`, or custom objects) raises `TypeError` across
all methods unless projected into supported types via `normalizer=`.

## Standalone Comparison, Canonical Keys & Filtering

Derive domain-specific specs with `replace()` to compare payloads directly, deduplicate unhashable dicts in a `set`,
or generate deterministic cache keys:

```python
from mappingtools.equivalence import Equivalence, SequenceMode

payload_eq = Equivalence.JSON.replace(
    sequence_mode=SequenceMode.SET,
    ignore_keys=['request_id'],
    ignore_none_values=True,
    float_precision=2,
)

a = {'request_id': 'r1', 'score': 1.001, 'note': None, 'tags': ['ops', 'admin', 'ops']}
b = {'request_id': 'r2', 'score': 1.004, 'tags': ['admin', 'ops']}

assert payload_eq.equal(a, b) is True
assert payload_eq.canonicalize(a) == payload_eq.canonicalize(b)
assert payload_eq.fingerprint_hex(a) == payload_eq.fingerprint_hex(b)

# Deduplicate unhashable mappings using exact 0%-collision canonical keys
seen = {}
for item in (a, b):
    seen.setdefault(payload_eq.canonicalize(item), item)
assert len(seen) == 1
```

## Projecting Custom Types (`normalizer=`)

Because unsupported types fail closed with `TypeError`, pass a pure, deterministic, non-mutating `normalizer` to
project domain types into built-in values. It runs **at most once per visited node on entry**:

```python
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from mappingtools.equivalence import Equivalence


def project_domain(value: object) -> object:
    if isinstance(value, Decimal):
        return ('decimal', str(value.normalize()))
    if isinstance(value, datetime):
        dt = value.astimezone(timezone.utc) if value.tzinfo else value
        return ('datetime', dt.isoformat())
    if isinstance(value, Enum):
        return ('enum', type(value).__qualname__, value.value)
    return value


class Status(Enum):
    OK = 'ok'


eq = Equivalence(normalizer=project_domain)
left = {'price': Decimal('10.00'), 'at': datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc), 'status': Status.OK}
right = {'price': Decimal('10'), 'at': datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc), 'status': Status.OK}

assert eq.equal(left, right) is True
```

## Custom Hasher Factories

By default, `fingerprint()` uses `hashlib.blake2b(digest_size=32, person=b'mt.eq.v1')` with wire version
`FORMAT_VERSION = 1`. Pass `digest_size` (`1..64`) for shorter/longer BLAKE2b digests, or pass any zero-argument
fixed-width `HasherFactory` directly via `hasher=` (mutually exclusive with `digest_size=`):

```python
import hashlib
from functools import partial
from mappingtools.equivalence import Equivalence

eq = Equivalence.JSON
blake128 = eq.fingerprint({'a': 1}, digest_size=16)
sha256_hex = eq.fingerprint_hex({'a': 1, 'b': 2.0}, hasher=hashlib.sha256)
custom_blake = eq.fingerprint({'a': 1}, hasher=partial(hashlib.blake2b, digest_size=16, person=b'my.app.1'))
```

!!! note "Custom `hasher=` Domain Separation"
    Passing `hasher=` omits the default `person=b'mt.eq.v1'` personalization (so `partial(hashlib.blake2b, digest_size=16)`
    produces a different digest than `digest_size=16`). Custom factories must return fixed-width `bytes` digests and own
    their own format/version namespacing.

## Integrating with `combine()`

Combine `Equivalence` with [Controlled Descent (`stop_when`)](operators.md#controlled-descent-stop_when) to resolve
and measure stopped `dict`/`list` atoms cleanly — see also [Recipe #34](../recipes.md) for a complete runnable
end-to-end example.

```python
from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import DecisionMetric, Resolver
from mappingtools.transformers import simplify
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
# metrics['PROVENANCE'] == {'tags': 1}  # identity-first: tree2's exact object won

# 2. Union collects distinct WHOLE conflicting atoms (NOT element-wise list union)
unioned = combine(
    {'tags': ['admin', 'ops']},
    {'tags': ['viewer']},
    stop_when=StopRule.at_key('tags'),
    op=Resolver.union(tag_eq),
)
tags_union = unioned['tags']
assert len(tags_union) == 2
assert list(tags_union) == [['admin', 'ops'], ['viewer']]
assert ['OPS', 'ADMIN'] in tags_union          # `in` is equivalence-aware under tags_union.eq
assert tags_union.eq == tag_eq
assert simplify(unioned) == {'tags': [['admin', 'ops'], ['viewer']]}  # JSON-export friendly

# 3. Multiple bound metrics side by side using custom `name=`
ci = Equivalence(case_sensitive=False)
_, compared = combine(
    {'name': 'Alice'},
    {'name': 'alice'},
    op=Resolver.LAST,
    decision_metrics=[
        DecisionMetric.CONFLICT_COUNT.with_equivalence(ci, name='CI_CONFLICTS'),
        DecisionMetric.CONFLICT_COUNT.with_equivalence(Equivalence.STRICT, name='STRICT_CONFLICTS'),
    ],
)
assert compared['CI_CONFLICTS'] == {'name': 0}
assert compared['STRICT_CONFLICTS'] == {'name': 1}
```

!!! warning "Common Pitfalls"

    - **`Resolver.union(eq)` collects whole atoms:** It deduplicates distinct conflicting values into an `AtomUnion`
      rather than flattening or merging list elements. Note also that `in` checks equivalence under `union.eq`,
      whereas `==` performs strict multiset comparison of the stored representatives.
    - **`float_precision` boundary cliffs:** Quantization rounds with IEEE-754 banker's rounding (`round(2.5, 0) == 2.0`,
      `round(2.675, 2) == 2.67`), so adjacent numbers straddling a midpoint fall into different buckets.
    - **`Equivalence.JSON` is not a JSON validator:** It does not reject `NaN`, `±Infinity`, `bytes`, `tuple`, or `set`.
    - **`StopRule.EMPTY` + `ignore_none_values=True`:** `{'a': None}` is structurally non-empty to `StopRule.EMPTY` even
      though it is equivalent to `{}` under `ignore_none_values=True`.
    - **Shallow immutability / live references:** `AtomUnion` and `Resolver.strict(eq)` keep live references to input
      containers; mutating an input atom retroactively breaks uniqueness invariants.
    - **Raw values in error/audit formatting:** `Resolver.strict(eq)` and `AUDIT` truncate large values with `reprlib`,
      but small atoms may still display fields ignored by `ignore_keys` (such as secrets).
    - **Versioned TLV, not RFC 8785 JCS:** `FORMAT_VERSION = 1` digests are content-canonical and not bound to the
      `Equivalence` config itself; namespace keys explicitly when mixing specs in one cache.
