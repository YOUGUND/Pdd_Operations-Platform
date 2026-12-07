#!/usr/bin/env python3
"""下载 Vue 3 到 app/static/vendor，供离线使用。"""
from __future__ import annotations

import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "app", "static", "vendor", "vue.global.js")
URL = "https://cdn.jsdelivr.net/npm/vue@3.5.13/dist/vue.global.js"


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    print("downloading", URL)
    urllib.request.urlretrieve(URL, OUT)
    print("saved", OUT, os.path.getsize(OUT), "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
