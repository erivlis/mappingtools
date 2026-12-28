## v0.20.0 (2026-12-28)

### Feat

- **equivalence**: add structural equivalence, fingerprinting, and resolver/metric integration
- **operators**: add controlled descent stop rules and decision-tree metrics (#7)

### Fix

- **equivalence**: memoize container digests unconditionally
- **equivalence**: resolve second-pass council edge cases and hot-path regressions
- **equivalence**: address council review findings for structural equivalence
- **equivalence**: work around Python <3.13 frozen slots setattr bug
- **operators**: fix combine key order, missing guard, metric iterables, and bool/int strictness (#6)

### Refactor

- **equivalence**: handle scalars before tracking ancestors

## v0.19.0 (2026-10-17)

### Feat

- Adds change and conflict count decision metrics.

### Refactor

- Adjusts `Aggregation` enum formatting for better readability.
- Clarifies aggregation, improves error handling, and relaxes zip strictness.
- Removes `_compat` module, uses `datetime.UTC` and clarifies tests.
- Refactors `flatten` large data test for clarity.
- **DecisionMetric**: Refines decision metric operators using Protocol.

## v0.18.2 (2026-07-01)

### Refactor

- Organizes `combine` function and refines decision metric logic.

## v0.18.1 (2026-06-30)

### Refactor

- **resolvers**: Introduces prefer resolvers; refines coalesce to check None.

## v0.18.0 (2026-06-30)

### Feat

- **flatten**: Expands to flatten lists and adds key format options.

### Refactor

- **flatten**: Refactors flatten key formatting for improved performance.
- Refines unique strings perf test with `perf_counter_ns`.

## v0.17.1 (2026-06-20)

### Refactor

- **operators**: Renames `_combine_impl` and simplifies its return logic.
- **operators**: Refactors combine operator, integrating metrics with overloads.

## v0.17.0 (2026-06-18)

### Feat

- **operators**: Implements decision metrics for the combine operator.

## v0.16.0 (2026-06-13)

### Feat

- **transformers**: Introduces traversal mode registry for object dispatch.

### Refactor

- Refactors traversal mode helpers and adds thread-safe registry.

## v0.15.0 (2026-06-11)

### Feat

- **transformers**: Adds `modify` function

## v0.14.2 (2026-06-11)

### Refactor

- Refactors `strictify` to use handlers and adds a new `modify` transformer.

## v0.14.1 (2026-06-02)

### Refactor

- Improves resolver documentation and simplifies coalesce logic.

## v0.14.0 (2026-06-02)

### Feat

- Adds COALESCE_LAST resolver and renames COALESCE to COALESCE_FIRST.
- Add benchmarking script for comparing `merge` and `combine` performance

## v0.13.1 (2026-05-10)

### Refactor

- Rename `lift` to `combine` across codebase and update related documentation

## v0.13.0 (2026-05-10)

### Feat

- Introduces LogicalResolver and expands lift's resolvers.
- Adds Smart Fetch tool and standardizes 'uv run' commands.

### Refactor

- Adopts NumericResolver enum in recipe examples.
- Separates numeric conflict resolvers into NumericResolver enum.
- Removes unused imports and clarifies graph connectivity recipe.
- update pivot benchmark

## v0.12.1 (2026-05-08)

### Fix

- makes `Resolver.member` instances callable.

## v0.12.0 (2026-05-08)

### Feat

- generalize tree merging with `lift` and `Resolver` enum.

### Fix

- improves filesystem recipe by correcting scan path and skipping .venv.
- expand reporting and filtering to cover all tracked keys.

### Refactor

- update telemetry aggregation to use `lift` and `Resolver.SUM`.
- `aggregation` module to `aggregations`; rename recipes and links.
- update imports to use mappingtools.typing module

## v0.11.1 (2026-04-08)

### Refactor

- update type imports to use local typing module

## v0.11.0 (2026-04-08)

### Feat

- implement merge function for deeply merging recursive tree structures
- updates

### Perf

- handle sequences in mapping assignment for improved efficiency

## v0.10.0 (2026-01-01)

### Feat

- add Lens for functional, immutable data access and transformation
- introduce `Aggregation` enum to centralize collection logic, add operators: rename and rekey, deprecate AggregationMode

### Refactor

- remove deprecated, redundant operators and their tests.
- simplify rekey by using 'aggregation' parameter for pivot function calls.
- simplify rekey to use aggregation functional primitives more cleanly.

## v0.9.0 (2025-12-15)

### Feat

- add `Dictifier` and `LazyDictifier` and factories.

### Fix

- tests

## v0.8.0 (2025-12-07)

### Feat

- **operators**: deprecate several operator functions.

## v0.7.0 (2025-12-06)

### Feat

- enhance `strictify` to support Mapping and Iterable handling in value conversion

### Fix

- reorder imports in `strictify.py` for PEP 8 compliance

## v0.6.0 (2025-10-26)

### Fix

- update type hint for atomic_operations method to use DictOperation

### Refactor

- move UTC import to compatibility module for cross-version support

## v0.5.0 (2025-08-31)

## v0.4.1 (2025-08-31)

## v0.4.0 (2025-03-25)

## v0.3.1 (2025-01-20)

## v0.3.0 (2025-01-18)

## v0.2.2 (2024-10-18)

## v0.2.1 (2024-10-18)

## v0.2.0 (2024-08-04)

## v0.1.0 (2024-07-29)

## v0.0.5 (2024-07-25)

## v0.0.4 (2024-07-24)

## v0.0.3 (2024-07-24)

## v0.0.2 (2024-07-24)

## v0.0.1 (2024-07-23)
