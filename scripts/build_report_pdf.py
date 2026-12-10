"""Render docs/REPORT.md (with its screenshots and plots) to docs/RAGOps_Technical_Report.pdf.

Needs `pip install markdown` and Google Chrome (headless print-to-PDF).
  python scripts/build_report_pdf.py
"""
import pathlib
import subprocess
import tempfile

import markdown

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"  # shortcut: macOS path; pass another browser path on Linux/Windows
HEADER = ("\n\n**MLOps Assignment 03 · Insurance Policy Question Answering (UBL Insurers policy wordings)**  \n"
          "Repository: <https://github.com/mmoeedz/mlops-ragops-assignment>\n")
CSS = """@page{size:A4 landscape;margin:12mm}
body{font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:10.5pt;line-height:1.4;color:#111}
h1{font-size:20pt;border-bottom:2px solid #1f3b57;padding-bottom:4px;color:#1f3b57}
h2{font-size:15pt;color:#1f3b57;margin-top:18px;border-bottom:1px solid #ccc;break-after:avoid}
h3{font-size:12pt;break-after:avoid}
table{border-collapse:collapse;font-size:8pt;margin:6px 0;break-inside:avoid}
th{background:#1f3b57;color:#fff}th,td{border:1px solid #bbb;padding:2px 5px}
tr:nth-child(even) td{background:#f3f5f8}
img{max-width:100%;max-height:140mm;display:block;margin:6px auto;break-inside:avoid;border:1px solid #ddd}
pre,code{font-family:Menlo,monospace;font-size:8.5pt;background:#f4f4f4}pre{padding:6px;white-space:pre-wrap}
blockquote{border-left:3px solid #1f3b57;margin:0;padding-left:10px;color:#333}"""


def main() -> None:
    md = (ROOT / "docs/REPORT.md").read_text(encoding="utf-8")
    title, rest = md.split("\n", 1)
    body = markdown.markdown(title + HEADER + rest, extensions=["tables", "fenced_code"])
    html = (f'<!DOCTYPE html><html><head><meta charset="utf-8"><base href="{(ROOT / "docs").as_uri()}/">'
            f"<style>{CSS}</style></head><body>{body}</body></html>")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as fh:
        fh.write(html)
    out = ROOT / "docs/RAGOps_Technical_Report.pdf"
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=10000",
                    f"--print-to-pdf={out}", pathlib.Path(fh.name).as_uri()], check=True, capture_output=True)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
