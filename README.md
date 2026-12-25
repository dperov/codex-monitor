# codex-monitor

A local Python console monitor for Codex JSONL session logs on Windows and Linux. It reads logs without modifying them and requires no external Python packages or API credentials.

**Status:** initial implementation; compatibility with real Codex logs and Windows has not yet been validated.

## Installation

Install Python 3.11 or newer and Git, then run:

```sh
git clone https://github.com/dperov/codex-monitor.git
cd codex-monitor
python codex_monitor.py --help
```

On Linux, use `python3` if `python` is unavailable. On Windows, `py -3` is another option.

## Quick start

```sh
python codex_monitor.py
python codex_monitor.py stats --today
python codex_monitor.py report --last 7d --output report.md
```

## 1. Live monitoring

Start the monitor in a separate terminal while working in Codex:

```sh
python codex_monitor.py monitor
```

The monitor reads existing active logs to establish counter baselines, then prints new usage events as they arrive. It discovers new session files and polls approximately every 500 ms. Press Ctrl+C to stop.

Columns:

| Column | Meaning |
|---|---|
| TIME | Event timestamp in UTC |
| SESSION | Session identifier |
| MODEL | Model from the latest turn context |
| EFFORT | Reasoning effort |
| INPUT | Input tokens, including cached input |
| CACHE | Cached input tokens |
| OUTPUT | Output tokens, including reasoning |
| REASON | Reasoning output tokens |
| USD | Estimated API-equivalent cost, or N/A |
| PWD | Working directory from the latest turn context |

Monitor a particular project or model:

```sh
python codex_monitor.py monitor --pwd "/home/user/projects/myapp"
python codex_monitor.py monitor --model gpt-6.2 --effort high
```

Model and effort names are examples: use the exact values recorded in your logs. Filters are exact string matches, including PWD.

## 2. Locate Codex logs

The default root is selected in this order:

1. Explicit repeatable `--root` arguments.
2. The CODEX_ROOT environment variable.
3. The CODEX_HOME environment variable.
4. The .codex directory in the current user's home directory.

The monitor recursively scans JSONL files under sessions/. Historical modes also scan archived_sessions/.

Linux example:

```sh
python codex_monitor.py --root "$HOME/.codex"
python codex_monitor.py stats --root "$HOME/.codex" --root "$HOME/.codex-work" --today
```

Windows PowerShell example:

```powershell
python codex_monitor.py --root "$env:USERPROFILE\.codex"
python codex_monitor.py monitor --root "C:\Codex\work" --root "C:\Codex\personal"
python codex_monitor.py stats --today --pwd "D:\Projects\myapp"
```

Use root directories, not individual JSONL files or the sessions directory itself.

## 3. Historical statistics

```sh
python codex_monitor.py stats --today
python codex_monitor.py stats --yesterday
python codex_monitor.py stats --week
python codex_monitor.py stats --month
python codex_monitor.py stats --last 24h
python codex_monitor.py stats --last 7d
python codex_monitor.py stats --from 2026-12-01T00:00:00Z --to 2026-12-26T00:00:00Z
```

Periods use UTC. Today starts at midnight, week starts on Monday, and month starts on the first day. The default period is today. The end timestamp is exclusive; the example includes December 25. Use explicit timezone offsets for custom boundaries. Rolling periods should use positive integer hours (h) or days (d).

Group by project, model, effort, session, day or hour:

```sh
python codex_monitor.py stats --today --by pwd
python codex_monitor.py stats --week --by model
python codex_monitor.py stats --week --by effort
python codex_monitor.py stats --last 24h --by session
python codex_monitor.py stats --month --by day
python codex_monitor.py stats --today --by hour
```

Combine filters and export results:

```sh
python codex_monitor.py stats --last 7d --model gpt-6.2 --effort high --by pwd
python codex_monitor.py stats --month --by model --format json --output usage.json
python codex_monitor.py stats --week --by pwd --format csv --output usage.csv
```

Text output is the default. Each group includes event count, token totals, known estimated USD and the number of priced events.

## 4. Configure API-equivalent pricing

The bundled pricing.json is loaded automatically. Edit it or provide an alternative with --pricing. Each model maps to three USD prices per million tokens, in this order: uncached input, cached input, output.

```json
{
  "example-model": [2.00, 0.20, 8.00]
}
```

These are illustrative prices, not current OpenAI tariffs. Replace the model key and values with the exact logged model name and applicable prices.

```sh
python codex_monitor.py monitor --pricing pricing.json
python codex_monitor.py stats --today --pricing pricing.json --by model
python codex_monitor.py report --last 7d --pricing pricing.json --output report.md
```

Cost = ((input - cached) * input price + cached * cached price + output * output price) / 1,000,000.

Reasoning tokens are already included in output and are not charged twice. Unknown models have no price estimate. Aggregated USD includes only priced events; check the priced count before interpreting totals.

**These estimates are not ChatGPT subscription charges or allowance consumption.**

## 5. Markdown diagnostic reports

```sh
python codex_monitor.py report --today
python codex_monitor.py report --yesterday --output yesterday.md
python codex_monitor.py report --week --pricing pricing.json --output weekly.md
python codex_monitor.py report --last 7d --pwd "/home/user/projects/myapp" --output project.md
```

Reports include summary totals, breakdowns by project/model/effort/session/day/hour, event-level diagnostic warnings and data-quality counters. Without --output, Markdown is printed to stdout.

Current diagnostic thresholds:

| Warning | Condition |
|---|---|
| Large input | More than 100,000 input tokens |
| Low cache ratio | At least 10,000 input tokens and less than 50% cached |
| High reasoning ratio | At least 1,000 output tokens and more than 90% reasoning |
| Expensive event | Known estimated cost above USD 0.10 |

Warnings are heuristics, not proof of inefficiency. Thresholds are currently fixed in the source.

## Thread report

```powershell
python codex_monitor.py thread --pwd "C:\Projects\ai-ghostworker"
python codex_monitor.py thread --format json --output thread.json
```

Selects the latest matching session file by recorded activity, including archived logs. Without --pwd, uses the current directory. Windows paths are matched case-insensitively. A thread matches if any recorded working directory matches; totals cover its entire lifetime, not just that directory. Reports include start and last activity (UTC), first and last user messages, last usage model and effort, last input and cached token counts, context window if available, lifetime totals, priced coverage and data-quality counters. Missing fields are N/A (JSON null). Last cached tokens do not measure current server cache. Duplicate session copies are not merged; the latest file wins. Counter resets retain existing accounting limitations. Prompt text may contain secrets; review before sharing. Text and JSON are supported; period, model and effort filters are rejected.

## Debug logging

Enable diagnostic logging with `--debug` in any mode. Messages are written simultaneously to the console (stderr) and to an append-only UTF-8 log file, `codex-monitor.log` in the current directory by default.

```sh
python codex_monitor.py monitor --debug
python codex_monitor.py stats --today --debug --debug-log stats-debug.log
python codex_monitor.py report --week --debug --debug-log report-debug.log --output report.md
```

Debug output includes session discovery, period boundaries, scan totals and errors. Use --trace for individual token events, timestamps, duplicate counters, incomplete lines, prices and period-filter decisions. --trace implies --debug. Standard output remains separate for usage data. The log may contain local paths and session identifiers; review it before sharing. Debug logging is disabled by default; --debug-log alone does not enable it.

## CLI reference

| Argument | Purpose |
|---|---|
| monitor / stats / report / thread | Mode; monitor is the default |
| --root PATH | Codex root; repeat for multiple roots |
| --pricing PATH | JSON price configuration |
| --pwd PATH | Exact working directory filter |
| --model NAME | Exact model filter |
| --effort NAME | Exact reasoning effort filter |
| --today / --yesterday / --week / --month | Calendar period for historical modes |
| --last 24h / --last 7d | Rolling period |
| --from TIMESTAMP | Custom start |
| --to TIMESTAMP | Exclusive end |
| --by FIELD | Statistics grouping: pwd, model, effort, session, day, hour |
| --format text/json/csv | Statistics output format |
| --output PATH | Write statistics or report to a file |
| --debug | Enable console and file diagnostic logging |
| --trace | Enable detailed per-event logging (implies --debug) |
| --debug-log PATH | Debug log path (default: codex-monitor.log) |
| --help | Show command-line help |

Live mode writes to stdout; period, grouping, format and output options are intended for historical modes. Reports always use Markdown and include all supported groupings.

## Accounting and limitations

- Usage is calculated from differences in cumulative token counters; unchanged counters are ignored.
- Counter resets are flagged and the reset event is skipped. Last-usage mismatches and invalid records are counted.
- Incomplete trailing JSONL lines are deferred until a newline arrives.
- Historical state is reconstructed before applying the time filter.
- Events are not verified individual model requests. Duplicate session copies across distinct files may inflate totals.
- Rate limits, tool failure analysis, advanced session diagnostics and configurable diagnostic thresholds are not implemented.
- Synthetic automated tests and cross-platform validation are pending.
