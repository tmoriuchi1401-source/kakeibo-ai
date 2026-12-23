# Keep both hosted cores working through the general suite

The general synthetic job previously assigned alternating filenames to two
fixed pytest processes. A slow half held the job open after the other process
finished. Identical tested source can then exceed the existing 60-minute job
limit on a slower hosted runner.

The same inventory is now divided into sixteen deterministic, disjoint batches.
At most two pytest processes run at once. When either finishes, its core takes
the next batch. Each process keeps the existing privacy selection, pytest
options and isolated temporary directory. All test files remain included once;
the sensitive selection continues through its existing sequential invocation.

An empty filtered batch is pytest exit 5, not a successful test. The aggregate
requires at least one successful selected batch and rejects every other error
code. Launch failures terminate and reap already running children. No workflow
job, runner, permission, secret, timeout or production execution path changes.

The scheduling unit tests establish inventory preservation, bounded concurrency,
continued work while a slow batch runs, error propagation, empty-selection
handling and cleanup. Actual hosted timing and total selected-test counts must
be compared using complete CI runs; these tests do not claim a speedup or
production receipt acceptance.
