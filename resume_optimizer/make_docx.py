"""
Called by Claude Code directly — takes a JSON file path and produces a .docx.
Usage: python make_docx.py path/to/data.json output/filename.docx
"""
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from docx_writer import write_docx

if len(sys.argv) < 3:
    sys.exit("Usage: python make_docx.py <data.json> <output.docx>")

data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
out  = write_docx(data, sys.argv[2])
print(f"DOCX saved: {out}")
