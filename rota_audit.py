#!/usr/bin/env python3
"""Rota Audit: catch the shift-plan mistakes humans make at 1 a.m.

Reads a long-format CSV rota (date,person,shift) plus an optional JSON
config, then checks coverage, rest days, consecutive runs, turnaround
gaps between shifts, double-bookings and workload fairness.
Standard library only. Exit 0 = clean, 1 = problems found, 2 = bad input.
"""
import argparse, csv, json, math, sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta

DEFAULTS = {
    "shifts": {  # name -> [start, end] in 24h "HH:MM"; end <= start = overnight
        "early": ["09:00", "18:00"],
        "mid": ["11:00", "20:00"],
        "late": ["14:00", "23:00"],
        "night": ["23:00", "07:00"],
    },
    "off": ["off", "rest", "-"],          # shift names that mean a day off
    "min_coverage": {},                   # shift -> people needed every day
    "max_consecutive": 6,                 # working days in a row
    "min_rest_per_week": 1.0,             # rest days per 7 rota days
    "min_turnaround_hours": 11.0,         # gap between end and next start
    "fairness_tolerance": 0.25,           # hours may deviate this fraction
}

def parse_clock(text):
    hour, minute = text.split(":")
    return time(int(hour), int(minute))

def shift_span(day, window):
    start = datetime.combine(day, parse_clock(window[0]))
    end = datetime.combine(day, parse_clock(window[1]))
    if end <= start:  # overnight shift ends the next morning
        end += timedelta(days=1)
    return start, end

def load_config(path):
    config = json.loads(json.dumps(DEFAULTS))  # deep copy
    if path:
        with open(path, encoding="utf-8") as handle:
            override = json.load(handle)
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key].update(value)
            else:
                config[key] = value
    return config

def read_rota(path, config):
    """Return (entries, problems). Entries: dicts with day/person/shift."""
    entries, problems, seen = [], [], {}
    off = {name.lower() for name in config["off"]}
    known = {name.lower() for name in config["shifts"]} | off
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
        fields = [name.strip() for name in (rows[0].keys() if rows else [])
                  if name]
        lowered = {name.lower() for name in fields}
        if "date" in lowered and not {"person", "shift"} <= lowered:
            rows = wide_to_long(rows, fields)  # date,Ana,Ben,... layout
        elif not {"date", "person", "shift"} <= lowered:
            raise ValueError("CSV needs date,person,shift columns")
        for number, row in enumerate(rows, start=2):
            row = {(k or "").strip().lower(): (v or "").strip()
                   for k, v in row.items()}
            if not any(row.values()):
                continue
            try:
                day = date.fromisoformat(row["date"])
            except ValueError:
                problems.append(f"line {number}: bad date {row['date']!r}")
                continue
            person, shift = row["person"], row["shift"].lower()
            if not person or not shift:
                problems.append(f"line {number}: missing person or shift")
                continue
            if shift not in known:
                problems.append(f"line {number}: unknown shift {shift!r}")
                continue
            key = (day, person)
            if key in seen and seen[key] != shift:
                problems.append(
                    f"{day} {person}: double-booked "
                    f"({seen[key]} and {shift})")
                continue
            if key in seen:
                problems.append(f"{day} {person}: duplicate {shift} row")
                continue
            seen[key] = shift
            entries.append({"day": day, "person": person, "shift": shift,
                            "off": shift in off})
    return entries, problems

def wide_to_long(rows, fields):
    """Turn a wall-chart rota (one column per person) into long rows."""
    date_key = next(name for name in fields if name.lower() == "date")
    people = [name for name in fields if name != date_key]
    long_rows = []
    for row in rows:
        for person in people:
            shift = (row.get(person) or "").strip()
            if shift:
                long_rows.append({"date": row.get(date_key, ""),
                                  "person": person, "shift": shift})
    return long_rows

def check_coverage(entries, config):
    problems, gaps = [], []
    counts = defaultdict(int)
    days = sorted({entry["day"] for entry in entries})
    for entry in entries:
        if not entry["off"]:
            counts[(entry["day"], entry["shift"])] += 1
    for day in days:
        for shift, needed in sorted(config["min_coverage"].items()):
            have = counts.get((day, shift.lower()), 0)
            if have < needed:
                problems.append(
                    f"{day}: {shift} coverage {have}, needs {needed}")
                gaps.append((day, shift.lower()))
    return problems, gaps

def suggest_cover(by_person, gaps, config):
    """Who is off that day and could cover without breaking the rules?"""
    suggestions = []
    for day, shift in gaps:
        start, end = shift_span(day, config["shifts"][shift])
        able = []
        for person, days in sorted(by_person.items()):
            entry = days.get(day)
            if entry and not entry["off"]:
                continue
            before = [e for d, e in days.items()
                      if d < day and not e["off"]]
            after = [e for d, e in days.items()
                     if d > day and not e["off"]]
            gap_before = gap_after = 999.0
            if before:
                last = max(before, key=lambda e: e["day"])
                _, last_end = shift_span(
                    last["day"], config["shifts"][last["shift"]])
                gap_before = (start - last_end).total_seconds() / 3600
            if after:
                nxt = min(after, key=lambda e: e["day"])
                next_start, _ = shift_span(
                    nxt["day"], config["shifts"][nxt["shift"]])
                gap_after = (next_start - end).total_seconds() / 3600
            run = 0
            cursor = day - timedelta(days=1)
            while cursor in days and not days[cursor]["off"]:
                run += 1
                cursor -= timedelta(days=1)
            if (min(gap_before, gap_after)
                    >= config["min_turnaround_hours"]
                    and run < config["max_consecutive"]):
                able.append(person)
        suggestions.append(
            f"{day} {shift}: could cover: "
            f"{', '.join(able) if able else 'nobody without breaking rules'}")
    return suggestions

def person_days(entries):
    by_person = defaultdict(dict)
    for entry in entries:
        by_person[entry["person"]][entry["day"]] = entry
    return by_person

def check_rest_and_runs(by_person, config):
    problems = []
    limit = config["max_consecutive"]
    for person, days in sorted(by_person.items()):
        ordered = sorted(days)
        span = (ordered[-1] - ordered[0]).days + 1
        rest = sum(1 for entry in days.values() if entry["off"])
        missing = span - len(days)  # unlisted days count as rest too
        expected = math.floor(span / 7 * config["min_rest_per_week"])
        if rest + missing < expected:
            problems.append(
                f"{person}: {rest + missing} rest days in {span}, "
                f"needs at least {expected}")
        run, previous = 0, None
        for day in ordered:
            if days[day]["off"]:
                run = 0
            elif previous and (day - previous).days == 1:
                run += 1
            else:
                run = 1
            if run == limit + 1:
                problems.append(
                    f"{person}: over {limit} working days in a row "
                    f"(still going on {day})")
            previous = day
    return problems

def check_turnaround(by_person, config):
    problems = []
    minimum = config["min_turnaround_hours"]
    for person, days in sorted(by_person.items()):
        worked = [days[day] for day in sorted(days) if not days[day]["off"]]
        spans = [shift_span(e["day"], config["shifts"][e["shift"]])
                 for e in worked]
        for (entry, (_, end)), (nxt, (start, _)) in zip(
                zip(worked, spans), zip(worked[1:], spans[1:])):
            gap = (start - end).total_seconds() / 3600
            if gap < minimum:
                problems.append(
                    f"{person}: only {gap:.1f}h between {entry['shift']} "
                    f"on {entry['day']} and {nxt['shift']} on {nxt['day']} "
                    f"(needs {minimum:g}h)")
    return problems

def summarise(by_person, config):
    """Hours, shifts, rest and weekend load per person, plus fairness."""
    people = {}
    for person, days in sorted(by_person.items()):
        hours = weekend = worked = 0.0
        for entry in days.values():
            if entry["off"]:
                continue
            start, end = shift_span(entry["day"],
                                    config["shifts"][entry["shift"]])
            hours += (end - start).total_seconds() / 3600
            worked += 1
            weekend += entry["day"].weekday() >= 5
        people[person] = {"hours": hours, "shifts": int(worked),
                          "weekend_shifts": int(weekend),
                          "rest_days": sum(1 for e in days.values()
                                           if e["off"])}
    problems = []
    if len(people) > 1:
        mean = sum(p["hours"] for p in people.values()) / len(people)
        if mean:
            for person, stats in people.items():
                drift = abs(stats["hours"] - mean) / mean
                if drift > config["fairness_tolerance"]:
                    problems.append(
                        f"{person}: {stats['hours']:.0f}h vs team mean "
                        f"{mean:.0f}h ({drift:.0%} off, tolerance "
                        f"{config['fairness_tolerance']:.0%})")
    return people, problems

def audit(path, config):
    entries, problems = read_rota(path, config)
    if not entries:
        raise ValueError("no usable rota rows")
    by_person = person_days(entries)
    coverage, gaps = check_coverage(entries, config)
    problems += coverage
    problems += check_rest_and_runs(by_person, config)
    problems += check_turnaround(by_person, config)
    people, fairness = summarise(by_person, config)
    problems += fairness
    days = [entry["day"] for entry in entries]
    return {"from": str(min(days)), "to": str(max(days)),
            "people": people, "problems": problems,
            "suggestions": suggest_cover(by_person, gaps, config)}

def render(report):
    lines = [f"Rota {report['from']} to {report['to']}", ""]
    width = max(len(name) for name in report["people"])
    for name, stats in report["people"].items():
        lines.append(
            f"{name:<{width}}  {stats['hours']:6.1f}h  "
            f"{stats['shifts']:2d} shifts  "
            f"{stats['weekend_shifts']} weekend  "
            f"{stats['rest_days']} rest")
    lines.append("")
    if report["problems"]:
        lines.append(f"{len(report['problems'])} problem(s):")
        lines += [f"  - {problem}" for problem in report["problems"]]
        if report.get("suggestions"):
            lines.append("")
            lines.append("Cover suggestions:")
            lines += [f"  - {item}" for item in report["suggestions"]]
    else:
        lines.append("No problems found. This rota holds together.")
    return "\n".join(lines)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("rota", help="CSV file: date,person,shift")
    parser.add_argument("--config", help="JSON rules file (see README)")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable report")
    args = parser.parse_args(argv)
    try:
        report = audit(args.rota, load_config(args.config))
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 1 if report["problems"] else 0

if __name__ == "__main__":
    sys.exit(main())
