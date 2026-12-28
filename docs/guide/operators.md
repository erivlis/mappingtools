---
icon: lucide/square-function
---

# Operators

!!! Abstract
    Operators are functions that perform operations on Mappings.

## combine

Combines two recursive tree structures using a binary operator `op` to resolve conflicts at decision boundaries (leaves,
structural mismatches such as a dict vs. a list, or matching containers halted by `stop_when`).

This is a powerful generalization of `merge`. It recursively walks two tree structures and applies `op` whenever it
encounters a conflict or a stopped container boundary.

You can pass a custom callable `(old, new) -> resolved` or use one of the pre-built strategies from the resolver enums:
`Resolver` (structural), `LogicalResolver` (bitwise/sets), or `NumericResolver` (math).

Some of the most common resolvers from the `Resolver` enum include:

* `Resolver.FIRST`: Keeps the original value (`tree1`).
* `Resolver.LAST`: Overwrites with the new value (`tree2`).
* `Resolver.COALESCE_FIRST`: Returns the first value if it is not `None`, otherwise the last value.
* `Resolver.COALESCE_LAST`: Returns the last value if it is not `None`, otherwise the first value.
* `Resolver.PREFER_FIRST`: Returns the first truthy value, otherwise the last value.
* `Resolver.PREFER_LAST`: Returns the last truthy value, otherwise the first value.
* `Resolver.ALL`: Combines both values into a tuple.
* `Resolver.FAIL`: Raises a `ValueError` on any conflict.
* `Resolver.STRICT`: Returns the value if both match exactly (`type(a) is type(b) and a == b`), else raises `ValueError`.
* `Resolver.UNION`: Combines hashable values into a flat `frozenset` (use `Resolver.union(eq)` for composite atoms).
* `Resolver.MARK`: Defers the conflict as `{'__conflict__': (first, last)}`.
* `Resolver.VOID`: Returns `MISSING`, dropping the conflicting key from the combined dict.
* `Resolver.strict(eq)` / `Resolver.union(eq)`: Equivalence-aware factories supporting composite `dict`/`list` atoms —
  see [Equivalence & Fingerprinting](equivalence.md).

If you just need the standard "last-wins" behavior, you can use the simpler `merge` operator, which is essentially
`combine(tree1, tree2, op=Resolver.LAST)`, barring the difference in handling list vs. scalars conflicts.

!!! Example "Combining with different conflict resolutions"

    <!-- name: test_combine -->

    ```python linenums="1"
    from mappingtools.operators import combine
    from mappingtools.resolvers import NumericResolver, Resolver
    
    tree1 = {"a": 1, "b": {"c": 10}}
    tree2 = {"a": 2, "b": {"c": 20}, "d": 5}
    
    # 1. Sum conflicts
    summed = combine(tree1, tree2, op=NumericResolver.SUM)
    print(summed)
    # output: {'a': 3, 'b': {'c': 30}, 'd': 5}
    
    # 2. Keep original values on conflict
    first_wins = combine(tree1, tree2, op=Resolver.FIRST)
    print(first_wins)
    # output: {'a': 1, 'b': {'c': 10}, 'd': 5}

    # 3. Coalesce None values
    tree3 = {"a": 0, "b": {"c": None}}
    coalesced = combine(tree3, tree2, op=Resolver.COALESCE_LAST)
    print(coalesced)
    # output: {'a': 2, 'b': {'c': 20}, 'd': 5}
    ```

### Controlled Descent (`stop_when`)

By default, `combine()` descends recursively into every matching `dict`/`dict` and `list`/`list` pair. Pass the
keyword-only `stop_when` predicate (receiving `(t1, t2, ctx)`) to halt recursion at chosen container pairs and resolve
them as indivisible atoms.

Start with the simplest tier that matches your domain:

1. **Presets:** `StopRule.DEEP` (default, same as `None`), `StopRule.MAPPINGS_ONLY` (descends `dict`s, treats `list`s as
   atomic — container-descent semantics only, not RFC 7396 `null` deletion), and `StopRule.SHALLOW` (merges root keys
   only; all child collections are atomic).
2. **Type, Path & Depth:** `StopRule.of_type(*types)` (matches runtime-checkable classes/protocols; `dict`/`list`
   subclasses descend and normalize to plain `dict`/`list` unless halted), `StopRule.at(*segments)` (exact lineage,
   supports `ANY` and `/` chaining), `StopRule.under(*segments)` (inclusive prefix; combine with `&`),
   `StopRule.at_key(*keys)`, and `StopRule.from_depth(d)`.
3. **Shape & Relational:** `StopRule.has_keys(*keys)` (value objects), `StopRule.EMPTY` (bilateral empty resets), and
   `StopRule.diff_key(key)` (discriminated unions).
4. **Custom Callables:** Any `(t1, t2, ctx: PathContext) -> bool` callable, optionally wrapped in
   `StopRule(fn, needs_context=...)` and composed with `|`, `&`, and `~`. `PathContext` exposes `lineage`, `depth`,
   `key`, `child()`, and `lens` (check `ctx.depth > 0` rather than `ctx.key is not None` because literal `None` dict
   keys also yield `key is None`).

```text
{'user': {'profile': {'name': 'Alice'}}}
 ^        ^           ^
 depth 0  depth 1     depth 2
 (root)   'user'      'profile'

from_depth(0) -> stops at root (merges nothing)
from_depth(1) -> merges root keys; stops at 'user' (= StopRule.SHALLOW)
from_depth(2) -> merges root and 'user'; stops at 'profile'
```

For quick list-atomic merges or custom domain predicates, use `StopRule.MAPPINGS_ONLY` or wrap a callable with
`StopRule(fn)` (see also [Recipe #33](../recipes.md)):

```python
from mappingtools.operators import combine
from mappingtools.resolvers import Resolver
from mappingtools.traversal import StopRule

# Keep all lists atomic while recursively merging dicts
merged = combine({'tags': ['a', 'b'], 'cfg': {'x': 1}}, {'tags': ['c'], 'cfg': {'y': 2}}, stop_when=StopRule.MAPPINGS_ONLY)
# merged == {'tags': ['c'], 'cfg': {'x': 1, 'y': 2}}

# Custom predicate: halt whenever a dict carries a truthy 'replace' marker
custom_rule = StopRule(lambda t1, t2, ctx: isinstance(t2, dict) and bool(t2.get('replace')))
patched = combine({'meta': {'a': 1, 'b': 2}}, {'meta': {'replace': True, 'a': 9}}, op=Resolver.LAST, stop_when=custom_rule)
# patched == {'meta': {'replace': True, 'a': 9}}
```

!!! Example "Halting descent for value objects and discriminated unions"

    ```python linenums="1"
    from mappingtools.operators import combine
    from mappingtools.resolvers import DecisionMetric, Resolver
    from mappingtools.traversal import ANY, StopRule

    t1 = {
        'price': {'amount': 100, 'currency': 'USD'},
        'shape': {'type': 'circle', 'r': 5},
        'users': [{'address': {'city': 'TLV', 'zip': '1'}}],
    }
    t2 = {
        'price': {'amount': 90, 'currency': 'EUR'},
        'shape': {'type': 'rect', 'w': 3, 'h': 4},
        'users': [{'address': {'city': 'NYC'}}],
    }

    rule = (
        StopRule.has_keys('amount', 'currency')
        | StopRule.diff_key('type')
        | (StopRule.at('users') / ANY / 'address')
    )
    combined, metrics = combine(
        t1,
        t2,
        op=Resolver.LAST,
        decision_metrics=[DecisionMetric.CONFLICT_COUNT, DecisionMetric.PROVENANCE],
        stop_when=rule,
    )
    # combined['price'] == {'amount': 90, 'currency': 'EUR'}
    # combined['shape'] == {'type': 'rect', 'w': 3, 'h': 4}  ('r' is not leaked)
    # combined['users'] == [{'address': {'city': 'NYC'}}]     ('zip' is not leaked)
    # metrics['CONFLICT_COUNT'] == {'price': 1, 'shape': 1, 'users': [{'address': 1}]}
    # metrics['PROVENANCE'] == {'price': 1, 'shape': 1, 'users': [{'address': 1}]}
    ```

!!! warning "Common Pitfalls with `stop_when`"

    - **Operator precedence (`~` > `/` > `&` > `|`):** Always parenthesize `~(StopRule.at('a') / 'b')`; omitting
      parentheses parses as `(~StopRule.at('a')) / 'b'` and raises `TypeError`.
    - **Standalone `~rule` stops at root:** `stop_when` is evaluated at `depth == 0`, so `~StopRule.at_key('config')`
      returns `True` at the root and halts the entire merge.
    - **Negating a `dict`-only rule leaks into lists:** `~StopRule.has_keys('a')` also returns `True` for every
      `(list, list)` pair because `has_keys()` returns `False` on lists.
    - **Associativity scope:** Only pure path/depth rules and exact container-type rules (`StopRule.of_type(list)`) are
      associative. Content-dependent rules (`EMPTY`, `has_keys`, `diff_key`) and subtype rules (`of_type(SubDict)`)
      follow left-fold patch semantics.
    - **Empty resets at the root:** `StopRule.EMPTY` stops when either root is `{}` or `[]`. Pair with
      `StopRule.from_depth(1) & StopRule.EMPTY` to preserve root `{}` as an identity element.
    - **Partial-patch trade-off:** `has_keys('amount', 'currency')` stops when *either* dict matches, and `diff_key()`
      stops when a key is present on only one side, so partial patches drop unmentioned fields under `Resolver.LAST`.
    - **Live container aliasing & non-mutation:** `combine()` returns live references to winning input containers and
      unilateral branches. Never mutate `t1`/`t2` in place inside `stop_when` or `op` (doing so corrupts decision
      metrics); copy inside `op` if you need output-to-input mutation isolation.
    - **Matching container pairs only:** `stop_when` is never called on `MISSING`, scalars, or mismatched container
      types (for example, `dict` vs. `list`).
    - **`Resolver.UNION` & built-in container equality:** `Resolver.UNION` raises `TypeError: unhashable type` on
      stopped `dict`/`list` atoms, and built-in `AUDIT`/`CONFLICT_COUNT`/`CHANGELOG`/`CHANGE_COUNT` compare stopped
      containers with Python `==` (for example, `{'type': True} == {'type': 1}` reports `'clean'`/`0` even when
      `diff_key('type')` stopped). Use `Resolver.union(eq)` and `DecisionMetric.<MEMBER>.with_equivalence(eq)` — see
      [Equivalence & Fingerprinting](equivalence.md).

### Decision Metrics

You can optionally extract side-channel metadata companion trees about **how** the combination occurred (e.g., tracking
provenance, conflict audits, or mutation changelogs) in a single high-performance recursive traversal pass.

To do this, pass any non-`str`/`bytes` iterable of strategies (`DecisionMetric`) or custom callbacks to the
`decision_metrics` parameter. When passed, `combine` will return a 2-tuple: `(combined_tree, metrics_dict)`.

Decision metrics mirror the **decision tree**, not necessarily the output data tree: whenever conflict resolution
produces or stops at a container (`dict` or `list`), each metric is emitted once at that decision boundary.

| Output Tree | Decision Metric Tree (`CONFLICT_COUNT`) |
| :--- | :--- |
| `{'price': {'amount': 90, 'currency': 'EUR'}}` | `{'price': 1}` |
| `{'a': {'__conflict__': (1, 99)}}` (`Resolver.MARK`) | `{'a': 1}` |
| `{'b': 2}` (`'a'` dropped by `Resolver.VOID`) | `{'b': 0}` (`'a'` omitted; list slots retain `MISSING`) |

For equivalence-aware conflict resolution (`Resolver.strict(eq)`, `Resolver.union(eq)`) and matching metrics
(`DecisionMetric.<MEMBER>.with_equivalence(eq)`), see [Equivalence & Fingerprinting](equivalence.md).

```python linenums="1"
from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import DecisionMetric, Resolver
from mappingtools.traversal import StopRule

tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
merged, metrics = combine(
    {'tags': ['admin', 'ops']},
    {'tags': ['OPS', 'admin']},
    stop_when=StopRule.at_key('tags'),
    op=Resolver.strict(tag_eq, keep='last'),
    decision_metrics=[DecisionMetric.CONFLICT_COUNT.with_equivalence(tag_eq)],
)
# metrics['CONFLICT_COUNT'] == {'tags': 0}
```

Built-in metric strategies include:

* `DecisionMetric.AUDIT`: Produces conflict log descriptions (e.g., ``"conflict: `10` vs `20` -> `20`"`` or `"clean"`).
* `DecisionMetric.CHANGELOG`: Tracks mutation status relative to `tree1` (`"added"`, `"updated"`, `"unchanged"`).
* `DecisionMetric.CHANGE_COUNT`: Counts the number of value modifications or additions relative to `tree1` (`1` if
  added/updated, `0` if unchanged).
* `DecisionMetric.CONFLICT_COUNT`: Counts the number of conflict resolutions at decision boundaries (`1` if a conflict
  occurred, `0` if clean).
* `DecisionMetric.PROVENANCE`: Tracks which tree (0: `tree1`, 1: `tree2`, `None`: composite/aggregative conflict) each
  decision boundary came from.

!!! Example "Extracting decision metrics in a single pass"

    <!-- name: test_combine_with_metrics -->

    ```python linenums="1"
    from mappingtools.operators import combine
    from mappingtools.resolvers import DecisionMetric, NumericResolver
    
    tree1 = {"a": 10, "b": {"c": 100}, "d": [1, 2]}
    tree2 = {"a": 20, "b": {"c": 200, "e": 300}, "d": [3]}
    
    # Extract multiple metadata trees simultaneously
    combined, metrics = combine(
        tree1, 
        tree2, 
        NumericResolver.SUM, 
        [DecisionMetric.PROVENANCE, DecisionMetric.AUDIT, DecisionMetric.CHANGELOG]
    )
    
    print(combined)
    # output: {'a': 30, 'b': {'c': 300, 'e': 300}, 'd': [4, 2]}
    
    print(metrics["PROVENANCE"])
    # output: {'a': None, 'b': {'c': None, 'e': 1}, 'd': [None, 0]}
    
    print(metrics["AUDIT"])
    # output: {'a': 'conflict: `10` vs `20` -> `30`', 'b': {'c': 'conflict: `100` vs `200` -> `300`', 'e': 'clean'}, 'd': ['conflict: `1` vs `3` -> `4`', 'clean']}
    
    print(metrics["CHANGELOG"])
    # output: {'a': 'updated', 'b': {'c': 'updated', 'e': 'added'}, 'd': ['updated', 'unchanged']}
    ```

## distinct

Yields distinct values for a specified key across multiple mappings.

!!! Example

    <!-- name: test_distinct -->
    
    ```python linenums="1"
    from mappingtools.operators import distinct
    
    mappings = [
        {'a': 1, 'b': 2},
        {'a': 2, 'b': 3},
        {'a': 1, 'b': 4}
    ]
    distinct_values = list(distinct('a', *mappings))
    print(distinct_values)
    # output: [1, 2]
    ```

## flatten

The `flatten` function takes a nested tree structure (dicts and lists) and converts it into a single-level dictionary.
The key path formatting can be customized using the `key_format` parameter with the `KeyFormat` enum:

* `KeyFormat.TUPLE`: Keys are path tuples of `(key, index, ...)`. (Default)
* `KeyFormat.STR`: Keys are string-joined path parts (e.g. `'"a","b","c"'`).
* `KeyFormat.JAVASCRIPT`: Keys are Javascript-style dot/bracket paths (e.g. `a[0].b`).
* `KeyFormat.JSONPATH`: Keys are RFC 9535 JSONPath strings (e.g. `$.a[0].b`).
* `KeyFormat.JSONPOINTER`: Keys are RFC 6901 JSON Pointer strings (e.g. `/a/0/b`).

!!! Example

    <!-- name: test_flattened -->
    
    ```python linenums="1"
    from mappingtools.operators import KeyFormat, flatten
    
    nested_dict = {
        'a': {'b': 1, 'c': {'d': 2}},
        'e': 3
    }
    
    # 1. Default (Tuple keys)
    flat_dict = flatten(nested_dict)
    print(flat_dict)
    # output: {('a', 'b'): 1, ('a', 'c', 'd'): 2, ('e',): 3}

    # 2. JSONPath keys
    jsonpath_dict = flatten(nested_dict, key_format=KeyFormat.JSONPATH)
    print(jsonpath_dict)
    # output: {'$.a.b': 1, '$.a.c.d': 2, '$.e': 3}
    ```

## inverse

Swaps keys and values in a dictionary.

!!! Example

    <!-- name: test_inverse -->
    
    ```python linenums="1"
    from mappingtools.operators import inverse
    
    original_mapping = {'a': {1, 2}, 'b': {3}}
    inverted_mapping = inverse(original_mapping)
    print(inverted_mapping)
    # output: defaultdict(<class 'set'>, {1: {'a'}, 2: {'a'}, 3: {'b'}})
    ```

## merge

A pure function (Monoid operation) to deeply merge two recursive tree structures. The merging strategy resolves
conflicts by overwriting existing values with new ones (right-side precedence), unless the conflict is a list vs.
scalar, in which case it concatenates (appends/prepends) the list.

Mathematically, this operation forms a composite Monoid:

- Last Monoid (Scalar Fallback): When resolving conflicts between simple values, the right-hand side (`tree2`) wins.
- Pointwise Monoid (Dictionary Merge): If the values are dictionaries, they are merged by key, recursively calling
  `merge` on the values.
- Zip Monoid (List Merge): If both are lists, they are zipped and merged positionally, substituting `MISSING` for
  missing indices.
- Free Monoid (Mixed List/Scalar): If one is a list and the other is a scalar/dict, it concatenates (appends/prepends).

Because it forms a Monoid, this function can be used with `functools.reduce` to collect an iterable of trees into a
single structure.

!!! Example "Merging two trees directly"

    <!-- name: test_merge -->

    ```python linenums="1"
    from mappingtools.operators import merge
    
    tree1 = {"a": 1, "b": [1, 2]}
    tree2 = {"b": [3], "c": 4}
    
    merged = merge(tree1, tree2)
    print(merged)
    # output: {'a': 1, 'b': [3, 2], 'c': 4}
    ```

!!! Example "Reducing an iterable of trees"

    Using Python's standard `functools.reduce`, we can easily merge an entire sequence of nested structures.

    <!-- name: test_merge_reduce -->

    ```python linenums="1"
    from functools import reduce
    from mappingtools.operators import merge

    trees = [
        {"a": 1, "b": {"c": 2}},
        {"b": {"d": 3}},
        {"a": 10}, # Overwrites previous "a"
    ]

    merged = reduce(merge, trees)
    print(merged)
    # output: {'a': 10, 'b': {'c': 2, 'd': 3}}
    ```

!!! Example "Deep merging with Lenses"

    If you need to merge data into a specific, deeply nested location of a larger tree, you can compose the `merge`
    function with an Optic (`Lens`).
    This avoids modifying the pure `merge` function with path traversal logic.

    <!-- name: test_merge_lens -->

    ```python linenums="1"
    from mappingtools.operators import merge
    from mappingtools.optics import Lens

    system_state = {"system": {"config": {"retries": 3}}}
    new_config = {"timeout": 30}

    # Focus specifically on the 'config' node inside 'system'
    config_lens = Lens.path("system", "config")

    # Apply the merge function OVER the focused node
    new_state = config_lens.modify(
        system_state, 
        lambda old: merge(old, new_config)
    )

    print(new_state)
    # output: {'system': {'config': {'retries': 3, 'timeout': 30}}}
    ```

## pivot

Reshapes a list of mappings into a nested dictionary based on index and column keys. Supports different aggregation
modes via `Aggregation`.

!!! Example

    <!-- name: test_pivot -->
    
    ```python linenums="1"
    from mappingtools.operators import pivot
    from mappingtools.aggregations import Aggregation
    
    data = [
        {"city": "NYC", "month": "Jan", "temp": 10},
        {"city": "NYC", "month": "Feb", "temp": 12},
        {"city": "LON", "month": "Jan", "temp": 5},
        {"city": "NYC", "month": "Jan", "temp": 20}, # Duplicate
    ]
    
    # Default mode (LAST wins)
    result = pivot(data, index="city", columns="month", values="temp")
    print(result)
    # output: {'NYC': {'Jan': 20, 'Feb': 12}, 'LON': {'Jan': 5}}
    
    # Aggregation mode: ALL (collect list)
    result_all = pivot(data, index="city", columns="month", values="temp", aggregation=Aggregation.ALL)
    print(result_all["NYC"]["Jan"])
    # output: [10, 20]
    ```

## reshape

A generalization of `pivot` that creates nested dictionaries (tensors) of arbitrary depth. While `pivot` is limited to 2
dimensions (Index, Columns), `reshape` accepts a sequence of keys to define the hierarchy.

!!! Example

    <!-- name: test_reshape -->

    ```python linenums="1"
    from mappingtools.operators import reshape
    from mappingtools.aggregations import Aggregation

    data = [
        {"country": "US", "state": "NY", "city": "NYC", "pop": 8.4},
        {"country": "US", "state": "CA", "city": "LA", "pop": 3.9},
        {"country": "UK", "state": "ENG", "city": "LON", "pop": 8.9},
        {"country": "US", "state": "NY", "city": "Albany", "pop": 0.1},
    ]

    # 3-Level Hierarchy: Country -> State -> City
    tree = reshape(data, keys=["country", "state", "city"], value="pop")
    
    print(tree["US"]["NY"]["NYC"])
    # output: 8.4

    # Aggregation: Sum population by Country -> State
    # (City is marginalized/ignored)
    state_pop = reshape(
        data, 
        keys=["country", "state"], 
        value="pop", 
        aggregation=Aggregation.SUM
    )
    
    print(state_pop["US"]["NY"])
    # output: 8.5

    # Deep Keys (using Lenses or Callables)
    # If your data is nested, you can use callables to extract keys.
    # This works perfectly with the library's `Lens` or standard `operator.itemgetter`.
    
    nested_data = [
        {"id": 1, "meta": {"region": "US"}, "val": 10},
        {"id": 2, "meta": {"region": "UK"}, "val": 20},
    ]
    
    # Group by meta.region
    deep_tree = reshape(
        nested_data, 
        keys=[lambda x: x["meta"]["region"]], 
        value="val"
    )
    # output: {'US': 10, 'UK': 20}
    ```

## rekey

Transforms keys of a mapping based on a factory function of `(key, value)`. This allows "re-indexing" a mapping where
the new key depends on the content of the value or a combination of the old key and value. Collisions are handled
according to the specified aggregation.

!!! Example

    <!-- name: test_rekey -->
    
    ```python linenums="1"
    from mappingtools.operators import rekey
    from mappingtools.aggregations import Aggregation
    
    mapping = {
        "alice": {"dept": "IT", "id": 1},
        "bob": {"dept": "HR", "id": 2},
        "charlie": {"dept": "IT", "id": 3},
    }
    
    # Re-index by 'id'
    by_id = rekey(mapping, lambda k, v: v["id"])
    print(by_id[1])
    # output: {'dept': 'IT', 'id': 1}
    
    # Group by 'dept' using Aggregation.ALL
    by_dept = rekey(mapping, lambda k, v: v["dept"], aggregation=Aggregation.ALL)
    print(list(by_dept.keys()))
    # output: ['IT', 'HR']
    print(len(by_dept["IT"]))
    # output: 2
    ```

## rename

Renames keys in a mapping based on a mapper (Mapping or Callable). If a key is not present in the mapper, it remains
unchanged. Collisions are handled according to the specified aggregation.

!!! Example

    <!-- name: test_rename -->
    
    ```python linenums="1"
    from mappingtools.operators import rename
    
    data = {"usr_id": 1, "usr_name": "Alice", "email": "alice@example.com"}
    
    # Using a mapping
    renamed = rename(data, {"usr_id": "id", "usr_name": "name"})
    print(list(renamed.keys()))
    # output: ['id', 'name', 'email']
    
    # Using a callable
    renamed_upper = rename(data, str.upper)
    print(list(renamed_upper.keys()))
    # output: ['USR_ID', 'USR_NAME', 'EMAIL']
    ```