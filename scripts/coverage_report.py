"""Coverage of the facts the matcher needs, per source of the offer (app/core/coverage.py).

    python -m scripts.coverage_report                     # print
    python -m scripts.coverage_report --save baseline     # print and keep it as "baseline" in ops.fact_coverage
    python -m scripts.coverage_report --compare baseline  # print with the change since "baseline"

A cell is "known/hard": the share of live offers, in %, that have the fact at all / have it as a fact that may
exclude a company. With --compare the change in percentage points follows in brackets. The numbers are read from
gold, so refresh the marts first (python -m scripts.refresh_marts).
"""

import argparse
import sys

from app.core import coverage
from app.db.session import engine


def _pct(part: object, whole: object) -> float | None:
    if part is None or not whole:
        return None
    return 100 * float(part) / float(whole)  # type: ignore[arg-type]


def _cell(row: dict[str, object], before: dict[str, object] | None, comparing: bool) -> str:
    known, hard = _pct(row["known"], row["offers"]), _pct(row["hard"], row["offers"])
    cell = f"{known:.0f}" + (f"/{hard:.0f}" if hard is not None else "")
    if not comparing:
        return cell
    if before is None:
        return f"{cell} (new)"
    known_before, hard_before = _pct(before["known"], before["offers"]), _pct(before["hard"], before["offers"])
    change = f"{known - (known_before or 0):+.0f}"
    if hard is not None:
        change += f"/{hard - (hard_before or 0):+.0f}"
    return f"{cell} ({change})"


def report(rows: list[dict[str, object]], before: list[dict[str, object]] | None = None) -> str:
    offers = {row["source"]: row["offers"] for row in rows}
    sources = [coverage.ALL] + sorted((s for s in offers if s != coverage.ALL), key=lambda s: (-offers[s], s))
    facts = list(dict.fromkeys(row["fact"] for row in rows))
    by_key = {(row["source"], row["fact"]): row for row in rows}
    before_by_key = {(row["source"], row["fact"]): row for row in before or []}
    comparing = before is not None

    table = [["fact", *sources]]
    for fact in facts:
        line = [fact]
        for source in sources:
            row = by_key.get((source, fact))
            line.append(_cell(row, before_by_key.get((source, fact)), comparing) if row else "")
        table.append(line)
    widths = [max(len(line[i]) for line in table) for i in range(len(table[0]))]

    split = ", ".join(f"{s} {offers[s]}" for s in sources[1:])
    head = f"Live offers: {offers.get(coverage.ALL, 0)} ({split})"
    if comparing:
        then = {row["source"]: row["offers"] for row in before or []}
        head += f"; before: {then.get(coverage.ALL, 0)}"
    lines = [head, "Share of offers with the fact, % known/hard" + (" (change in p.p.)" if comparing else ""), ""]
    lines += ["  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip() for line in table]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", metavar="LABEL", help="keep this measurement under LABEL (replaces an older one)")
    parser.add_argument("--compare", metavar="LABEL", help="show the change since the measurement saved as LABEL")
    args = parser.parse_args(argv)

    with engine.begin() as conn:
        rows = coverage.measure(conn)
        before = coverage.load(conn, args.compare) if args.compare else None
        if args.compare and not before:
            sys.exit(f"No measurement saved as {args.compare!r}")
        if args.save:
            coverage.save(conn, args.save, rows)
    print(report(rows, before))


if __name__ == "__main__":
    main()
