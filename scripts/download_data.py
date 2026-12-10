"""Download the UBL Insurers policy-wording PDFs (the dataset snapshot) into data/raw/.
  python scripts/download_data.py"""
import hashlib
import urllib.request
from pathlib import Path

BASE = "https://ublinsurers.com/media/policy-wordings/"
FILES = ["Domestic-Air-Travel-Policy-Wording.pdf", "Home-Insurance-Policy-Wording.pdf",
         "Motor-Insurance-Policy-Wording.pdf", "Personal-Accident-Insurance-Policy-Wording.pdf",
         "Policy-Wording-ScheduleEx.-Countries.pdf"]
OUT = Path(__file__).resolve().parent.parent / "data" / "raw"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        dest = OUT / f
        if not dest.exists():
            req = urllib.request.Request(BASE + f, headers={"User-Agent": "ragops-assignment"})
            dest.write_bytes(urllib.request.urlopen(req, timeout=120).read())
        print(f"{f:55s} {dest.stat().st_size:>9,d} bytes  sha256={hashlib.sha256(dest.read_bytes()).hexdigest()[:16]}")


if __name__ == "__main__":
    main()
