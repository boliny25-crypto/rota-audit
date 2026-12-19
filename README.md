# Rota Audit

**Discipline: Sprint** (300 lines, standard library only)

Shift rotas are usually written late at night by a tired manager, and the
mistakes are always the same: somebody's rest day quietly overwritten, a
night shift followed by an early shift two hours later, a Saturday with
nobody on the early shift, one person carrying every weekend. Rota Audit
reads the rota you already have and points at exactly those mistakes —
and for every uncovered shift it names who could cover without breaking
the rules themselves.

## Run it

```bash
python3 rota_audit.py sample_rota.csv --config sample_config.json
python3 rota_audit.py your_rota.csv            # defaults, no config
python3 rota_audit.py your_rota.csv --json     # machine-readable
python3 -m unittest                            # test suite
```

Exit code: `0` clean rota, `1` problems found, `2` unreadable input —
so it drops straight into a script or CI check before the rota is posted.

## Input

Long format, one row per person per day:

```csv
date,person,shift
2026-12-14,Ana,early
2026-12-14,Ben,off
```

The wall-chart layout works too — one column per person:

```csv
date,Ana,Ben
2026-12-14,early,off
```

Bad rows (broken dates, unknown shift names, blanks) are reported with
line numbers instead of crashing the audit.

## Rules (optional JSON config)

Defaults: shifts `early` 09–18, `mid` 11–20, `late` 14–23,
`night` 23–07 (overnight handled); at most 6 working days in a row;
at least 1 rest day per week; at least 11 hours between shifts;
hours within 25% of the team mean. Override any of it:

```json
{"min_coverage": {"early": 2, "late": 2},
 "max_consecutive": 5,
 "min_turnaround_hours": 12,
 "shifts": {"split": ["10:30", "20:00"]}}
```

## What it checks

- Double-bookings and duplicate rows for the same person and day
- Coverage: every configured shift staffed every day in the rota
- Rest days per week and longest run of working days
- Turnaround gaps, including overnight shifts ending next morning
- Fairness: hours vs team mean, weekend load, rest days per person
- Cover suggestions that respect turnaround and consecutive-day limits

## Decisions

One file, standard library only, no state: the audit is a pure function
of the CSV plus config, which keeps it honest under hostile input and
trivial to run anywhere Python 3 exists. Problems are collected, never
raised, so one bad row cannot hide the rest of the rota's problems.

## AI use

Built with an AI coding assistant (Muse) during the 72-hour window:
the assistant wrote the first implementation and tests from a problem
spec drawn from real kitchen rota practice; every rule, default and
edge case was reviewed and the sample output verified by hand.
