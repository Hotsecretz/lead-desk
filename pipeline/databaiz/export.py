"""Export the leads database to CSV files for analysis in Excel or Google Sheets.

  python -m databaiz.export            # writes to ./exports/
  python -m databaiz.export --out somewhere/

Creates:
  leads.csv       one row per lead, with its current status
  decisions.csv   every Docket/Hold/Dismiss/Assign, who and when
  checks.csv      every fact-check tick, who and when
  summary.csv     per source: documents, leads, assigned, dismissed,
                  and average hours from fetch to assignment
"""
from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

QUERIES = {
    "leads": """select id, created_at, source_short_name as source, category, severity,
                       severity_rule, headline, summary, quote, quote_verified, figures_ok,
                       status, status_by, status_at, doc_url, doc_file_url, doc_published_on,
                       model, prompt_version, rules_sha256
                from public.lead_feed order by created_at""",
    "decisions": """select d.id, d.lead_id, l.headline, d.status, d.note, d.editor_email, d.created_at
                    from public.decisions d join public.leads l on l.id = d.lead_id
                    order by d.created_at""",
    "checks": """select c.id, c.lead_id, c.level, c.item_index, c.checked, c.editor_email, c.created_at
                 from public.checks c order by c.created_at""",
    "summary": """select s.short_name as source,
                    count(distinct d.id) as documents,
                    count(distinct f.id) as leads,
                    count(distinct f.id) filter (where f.status = 'assigned') as assigned,
                    count(distinct f.id) filter (where f.status = 'dismissed') as dismissed,
                    count(distinct f.id) filter (where f.severity = 'High') as high,
                    round(avg(extract(epoch from (f.status_at - f.doc_fetched_at)) / 3600)
                          filter (where f.status = 'assigned')::numeric, 1) as avg_hours_to_assign
                  from public.sources s
                  left join public.documents d on d.source_id = s.id
                  left join public.lead_feed f on f.document_id = d.id
                  group by s.short_name order by leads desc""",
}


def export(database_url: str, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    with psycopg.connect(database_url, row_factory=dict_row, prepare_threshold=None) as conn:
        for name, sql in QUERIES.items():
            rows = conn.execute(sql).fetchall()
            path = out / f"{name}.csv"
            with path.open("w", newline="", encoding="utf-8") as f:
                cols = [c.name for c in conn.execute(sql + " limit 0").description] if not rows else list(rows[0])
                w = csv.DictWriter(f, fieldnames=cols)
                w.writeheader()
                w.writerows(rows)
            written.append(path)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="exports")
    args = ap.parse_args(argv)
    url = (os.getenv("DATABASE_URL") or "").strip() or None
    if not url:
        print("Set DATABASE_URL first.")
        return 2
    for p in export(url, Path(args.out)):
        print("wrote", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
