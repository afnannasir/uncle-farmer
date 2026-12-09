# Routing and combat decision benchmarks

Run `python perf/engineering/decision_bench.py .` from a checkout with test dependencies installed. Pass another checkout's root in place of the dot to compare revisions. In PowerShell set `$env:UNCLEFARMER_NO_NATIVE = "1"` for the Python fallback. Use the same interpreter, dependencies, and native library for both revisions. Check the native field in each output.

The JSON files record the original investigation on Windows and Python 3.14.7, before the class-profile merge. The baseline was f649bb7e. The after samples used a local checkout with both the NPC and combat changes. Rerun on the merged revision for current results. Each workload checks for stable outputs and records individual timings in nanoseconds after a separate cold call.

| Native workload | Median before (ms) | Median after (ms) | P95 before (ms) | P95 after (ms) |
| --- | ---: | ---: | ---: | ---: |
| NPC near goal | 0.034 | 1.710 | 0.045 | 2.741 |
| Blocked corridor | 1.269 | 3.792 | 1.701 | 12.701 |
| Simulated 20-second fight | 19.861 | 18.376 | 28.430 | 20.806 |

Check route validity before comparing timings. The old path could cross an occupied cell. With the Python fallback, the blocked corridor median dropped from 1,713.68 ms to 7.87 ms. The fight produced 15 casts in each run, with five different attacks after rotation changes. These elapsed times cover offline simulator work. Measuring live input latency requires game timestamps.
