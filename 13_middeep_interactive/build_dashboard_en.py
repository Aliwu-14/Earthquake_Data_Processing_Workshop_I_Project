#!/usr/bin/env python3
"""Build the dark English mid/deep dashboard HTML.

Reuses payload helpers from the original build_dashboard.py (read-only).
Writes middeep_interactive_dashboard_en.html next to this script, under
13_middeep_interactive/ at the repository root.
Does not overwrite middeep_interactive_dashboard.html.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "dashboard_template_en.html"
OUT_HTML = HERE / "middeep_interactive_dashboard_en.html"
ORIG = HERE / "build_dashboard.py"
CHINESE_HTML = HERE / "middeep_interactive_dashboard.html"


def load_orig():
    """Load the Chinese build script as a module without running it."""
    spec = importlib.util.spec_from_file_location("orig_build_dashboard", ORIG)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build() -> dict:
    """Write the English page from the same locked tables.

    Does not replace middeep_interactive_dashboard.html.

    Returns:
        The join report plus the written file size.
    """
    orig = load_orig()
    df, join_report = orig.load_joined()
    boundaries = orig.load_boundaries()
    payload = orig.compact_payload(df, boundaries)
    template = TEMPLATE.read_text(encoding="utf-8")
    if "__PLOTLY_JS__" not in template or "__PAYLOAD_JSON__" not in template:
        raise RuntimeError("dashboard template is missing injection markers")
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if "</script>" in payload_json.lower():
        raise RuntimeError("payload contains </script>; refusing to inject")
    plotly_js = orig._plotly_js_path().read_text(encoding="utf-8")
    html = template.replace("__PAYLOAD_JSON__", payload_json).replace(
        "__PLOTLY_JS__", plotly_js
    )
    # Safety: never replace the original Chinese page.
    if OUT_HTML.resolve() == CHINESE_HTML.resolve():
        raise RuntimeError("refusing to overwrite the Chinese dashboard HTML")
    OUT_HTML.write_text(html, encoding="utf-8")
    report = {
        **join_report,
        "html": str(OUT_HTML),
        "bytes": OUT_HTML.stat().st_size,
        "mb": round(OUT_HTML.stat().st_size / (1024 * 1024), 2),
        "n_events": len(df),
        "official_html_untouched": True,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    build()
