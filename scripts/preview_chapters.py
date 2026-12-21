"""Show which sections would reach Gemini. Reads a local PDF/DOCX, with no DB or API calls."""
import argparse
import sys
from pathlib import Path

from app.core.contracts import load_contracts
from app.core.parsers import parse_records
from app.extraction import chapters
from app.extraction.input import Document, build_text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--text", action="store_true", help="print the exact model input to stdout")
    args = parser.parse_args()
    path = args.path.resolve()
    contract = load_contracts()["call_document"]
    [record] = parse_records(contract, path.read_bytes())
    doc = Document("regulation", path.as_uri(), path.name, record["text"])
    plan = chapters.prepare(build_text("", [doc], full=True))
    stream = sys.stderr if args.text else sys.stdout
    for section in plan.sections:
        print(f"{'+' if section.selected else '-'} {section.line:5} {len(section.text):7}  {section.heading}", file=stream)
    selected = sum(len(s.text) for s in plan.sections if s.selected)
    print(f"Selected {selected} of {len(doc.text)} characters (excluding added headings)", file=stream)
    if args.text:
        print(plan.text)


if __name__ == "__main__":
    main()
