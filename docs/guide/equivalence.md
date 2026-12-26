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

All three core checks obey the universal equivalence invariant across supported values:

$$\text{eq.equal}(a, b) \iff \text{eq.canonicalize}(a) == \text{eq.canonicalize}(b) \iff \text{eq.fingerprint}(a) == \text{eq.fingerprint}(b)$$

Hardwired invariants guarantee every `Equivalence` instance is reflexive, symmetric, and transitive:

- `bool` is always distinct from `int` and `float` (`True != 1`, `False != 0`, `True != 1.0`).
- `-0.0` always canonicalizes to `+0.0` (after optional `float_precision` rounding).
- `NaN` always matches `NaN` (all NaN bit patterns collapse to one sentinel).
- Duplicate normalized mapping keys always raise `ValueError`.

## Presets & Configuration

- `Equivalence.STRICT` (`Equivalence()`): strict numeric and container types (`1 != 1.0`, `[1, 2] != (1, 2)`,
  `dict != OrderedDict`), unordered mappings, ordered sequences, case-sensitive. Unlike baseline `Resolver.STRICT`
  (which uses Python `==`), `Equivalence.STRICT` treats `NaN == NaN` and `-0.0 == +0.0`.
- `Equivalence.JSON` (`Equivalence(strict_numeric_types=False, strict_container_types=False)`): models JSON *value*
  equivalence (`1 == 1.0`, `list == tuple`, `dict == OrderedDict`) while keeping `bool` distinct from `int`/`float`.
- Use `eq.replace(**changes)` to derive variants from `STRICT` or `JSON`.
- `float_precision` uses transitive IEEE-754 banker's rounding (`round(v, precision)`) rather than non-transitive
  `math.isclose`, so values can be consistently hashed and canonicalized.

## Custom Hasher Factories

By default, `fingerprint()` uses `hashlib.blake2b(digest_size=32, person=b'mt.eq.v1')` with wire version
`FORMAT_VERSION = 1`. Pass any zero-argument `HasherFactory` directly with no wrapper lambda:

```python
import hashlib
from functools import partial
from mappingtools.equivalence import Equivalence

eq = Equivalence.JSON
sha256_hex = eq.fingerprint_hex({'a': 1, 'b': 2.0}, hasher=hashlib.sha256)
blake128 = eq.fingerprint({'a': 1}, hasher=partial(hashlib.blake2b, digest_size=16))
```

## Integrating with `combine()`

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
# metrics['PROVENANCE'] == {'tags': 1}

# 2. Union collects distinct WHOLE conflicting atoms (NOT element-wise list union)
unioned = combine(
    {'tags': ['admin', 'ops']},
    {'tags': ['viewer']},
    stop_when=StopRule.at_key('tags'),
    op=Resolver.union(tag_eq),
)
# unioned == {'tags': AtomUnion((['admin', 'ops'], ['viewer']))}
```

!!! warning "Common Pitfalls"

    - **`Resolver.union(eq)` collects whole atoms:** It deduplicates distinct conflicting values into an `AtomUnion`
      rather than flattening or merging list elements.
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
