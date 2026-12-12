"""Rebuild the compact Kolobok index from the original Yomitan package.

Input:  dict/kolobok_light.zip  (unchanged, CC BY-SA 4.0)
Output: dict/kolobok_ru_index.json.gz  (term/reading -> Russian senses)

The gzipped index loads in a couple of seconds instead of parsing 434 000
entries from the source package on every application start.
"""

import gzip
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.kolobok import KolobokDictionary  # noqa: E402

ARCHIVE = ROOT / "dict" / "kolobok_light.zip"
OUTPUT = ROOT / "dict" / "kolobok_ru_index.json.gz"


def main() -> None:
    started = time.time()
    index = KolobokDictionary.build_index(ARCHIVE)
    payload = json.dumps(
        index, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    with open(OUTPUT, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    print(f"Indexed forms: {len(index)}")
    print(
        f"Written: {OUTPUT}  {OUTPUT.stat().st_size / 1048576:.1f} MB  "
        f"({time.time() - started:.1f}s)"
    )


if __name__ == "__main__":
    main()
