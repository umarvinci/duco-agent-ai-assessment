"""Generate the four SYNTHETIC assessment input documents.

Usage: uv run python scripts/generate_synthetic_inputs.py [--out fixtures/inputs]

Outputs are deterministic for a given Pillow/PyMuPDF version. All content is fictional and
labelled as synthetic on the document itself.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from duco_agent.synthetic.documents import (
    USER_QUERY_TEXT,
    render_pt_invoice,
    render_radiology_pdf,
    render_surgical_estimate,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("fixtures/inputs"))
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "priya_pt_invoice.png": render_pt_invoice(),
        "aarav_mri_report.pdf": render_radiology_pdf(),
        "surgeon_estimate.jpg": render_surgical_estimate(),
        "user_query.txt": (USER_QUERY_TEXT + "\n").encode("utf-8"),
    }
    for name, data in files.items():
        (out / name).write_bytes(data)
        print(f"wrote {out / name} ({len(data):,} bytes)")


if __name__ == "__main__":
    main()
