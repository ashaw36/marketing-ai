"""Read-only local check for the configured Bailian digital-human service.

The API key is read by presenter_provider from the local environment only. This
script never prints, uploads, or stores the key. It performs the same low-cost
connection check used by the administrator page and does not create a voice,
submit a video, or call a paid generation task.
"""
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

import presenter_provider as service


def main():
    report=service.check_connection()
    print(json.dumps(report,ensure_ascii=False,sort_keys=True))
    return 0 if report.get('ready') else 2


if __name__=='__main__':
    raise SystemExit(main())
