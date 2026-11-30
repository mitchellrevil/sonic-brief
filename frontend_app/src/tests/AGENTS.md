# Frontend tests

- Give each production contract one primary test owner. Keep additional browser tests when they protect distinct transport, storage or lifecycle behaviour.
- Before consolidating tests, name the retained assertions and check the production entry points. Do not remove a test just because it is slow.
- Keep file isolation enabled. Use the Node project only after checking actual runtime dependencies; browser-dependent suites belong in the DOM project.
- Avoid resetting all modules unless a case needs fresh module state. Prefer real Web API implementations to mocks that supply the behaviour being asserted.
- Replace real waits with controlled time only when the same behaviour is still exercised. Retain native timers when testing uncaught browser errors, and observe the resulting request or state change.
- Compare timings on the same host and worker count. Preserve the CI browser suites and coverage thresholds; report hosted CI results separately from local benchmarks.
