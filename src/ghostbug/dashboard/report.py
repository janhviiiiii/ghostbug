"""Investigation reports: one session and its saved analysis, as Markdown or a standalone HTML page.

The dashboard offers them as downloads (Investigate page → Answer) so a finding can be attached to a
bug ticket or a project report without the dashboard running.
"""

from __future__ import annotations

import html
import re
import time
from typing import Any


def _when(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "unknown"


def _step(r: dict[str, Any]) -> str:
    body = f" `{r['body']}`" if r.get("body") else ""
    return f"{r['method']} {r['path']}{body}"


def _minimal_message(recorded: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """The shorter sequence may end in other numbers; show them, so nobody is surprised."""
    message = (result.get("crash") or {}).get("message")
    if not message or message == recorded.get("message"):
        return []
    return [f"After shrinking, the same bug says: {message}", ""]


def report_markdown(file: str, index: int, detail: dict[str, Any], saved: dict[str, Any]) -> str:
    a = saved["result"]
    s = saved.get("settings", {})
    reqs = detail["request_list"]
    f = detail.get("failure") or {}
    lines = [
        f"# GhostBug investigation: {file}, session {index + 1}",
        "",
        f"Investigated {_when(saved.get('analyzed_at'))}.",
        "",
        "## Summary",
        "",
        "| | |",
        "|---|---|",
        f"| Events recorded | {detail['events']} |",
        f"| Requests | {detail['requests']} |",
        f"| Overlapping request pairs | {len(detail['concurrent'])} |",
        f"| Crash | {f.get('label')} on `{f.get('request_name')}` |",
        f"| Crashes in recorded order | {'yes' if a['recorded_order_fails'] else 'no (timing-dependent)'} |",
        f"| Minimal reproduction | {len(a['minimal'])} of {a['request_count']} requests ({a['reduction'] * 100:.1f}% removed) |",
    ]
    v = a.get("verification")
    if v:
        lines.append(f"| Reliability | crashed in {v['reproduced']} of {v['runs']} replays |")
    lines += [
        "",
        f"Settings: verification runs {s.get('verify_runs', '–')}, max orders {s.get('max_orders', '–')}, "
        f"runs per test {s.get('runs_per_test', 1)}, min hits {s.get('min_hits', 1)}, "
        f"same bug means: {a.get('match', 'legacy')} matching.",
        "",
        "## The crash",
        "",
        f"Request #{f.get('index', 0) + 1} returned HTTP {f.get('status')}: **{f.get('label')}**"
        + (f": {f.get('message')}" if f.get("message") else ""),
        "",
        *_minimal_message(f, a),
    ]
    o = a.get("ordering")
    lines += ["## Ordering", ""]
    if o:
        lines.append(f"Replaying in the recorded order did not crash. {o['tries']} possible orders were tried"
                     + (f" (the first crash came at order {o['found_at']})" if o.get("found_at") else "") + "; "
                     f"the crash appears after {o['distance']} swap(s).")
        for t in o["triggers"]:
            lines.append(f"- Trigger pair: #{t['first'] + 1} `{reqs[t['first']]['path']}` before "
                         f"#{t['second'] + 1} `{reqs[t['second']]['path']}`")
    else:
        lines.append("Not needed: the recorded order already crashes.")
    d = a["ddmin"]
    lines += [
        "",
        "## Minimization (delta debugging)",
        "",
        f"{d['from']} → {d['to']} requests in {d['replays']} replays ({d['cache_hits']} cache hits, {d['seconds']:.2f} s).",
        "",
        "## Steps to reproduce",
        "",
    ]
    lines += [f"{k}. {_step(reqs[i])}" for k, i in enumerate(a["minimal"], 1)]
    lines += ["", "## Regression test", "", "```python", a["regression_test"].rstrip(), "```", ""]
    return "\n".join(lines)


def report_html(file: str, index: int, detail: dict[str, Any], saved: dict[str, Any]) -> str:
    """A standalone page (no external files) with the same content as the Markdown report."""
    out: list[str] = []
    in_table = in_code = in_list = False
    for line in report_markdown(file, index, detail, saved).splitlines():
        if line.startswith("```"):
            out.append("</pre>" if in_code else "<pre>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html.escape(line))
            continue
        esc = html.escape(line)
        # inline `code` and **bold**
        parts = esc.split("`")
        esc = "".join(f"<code>{p}</code>" if i % 2 else p for i, p in enumerate(parts))
        while "**" in esc:
            esc = esc.replace("**", "<strong>", 1).replace("**", "</strong>", 1)
        if line.startswith("|"):
            cells = [c.strip() for c in esc.strip("|").split("|")]
            if set(line) <= {"|", "-"}:
                continue
            if not in_table:
                out.append("<table>")
                in_table = True
            if cells != ["", ""]:
                out.append("<tr><th>" + cells[0] + "</th><td>" + cells[1] + "</td></tr>")
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        is_item = bool(re.match(r"\d+\. ", line)) or line.startswith("- ")
        if is_item and not in_list:
            out.append("<ol>" if line[0].isdigit() else "<ul>")
            in_list = line[0].isdigit() and "ol" or "ul"
        if not is_item and in_list:
            out.append(f"</{in_list}>")
            in_list = False
        if line.startswith("# "):
            out.append(f"<h1>{esc[2:]}</h1>")
        elif line.startswith("## "):
            out.append(f"<h2>{esc[3:]}</h2>")
        elif is_item:
            out.append(f"<li>{esc.split(' ', 1)[1]}</li>")
        elif line:
            out.append(f"<p>{esc}</p>")
    if in_table:
        out.append("</table>")
    if in_list:
        out.append(f"</{in_list}>")
    body = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>GhostBug investigation · {html.escape(file)} · session {index + 1}</title>
<style>
body {{ font: 15px/1.6 system-ui, "Segoe UI", sans-serif; color: #10282a; max-width: 860px; margin: 40px auto; padding: 0 24px; }}
h1 {{ font-size: 26px; border-bottom: 3px solid #1aa6aa; padding-bottom: 8px; }}
h2 {{ font-size: 18px; color: #0f6f72; margin-top: 30px; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ text-align: left; border-bottom: 1px solid #d6e4e2; padding: 6px 10px; vertical-align: top; }}
th {{ width: 42%; color: #4a6461; font-weight: 500; }}
code {{ background: #eef5f4; padding: 1px 5px; border-radius: 4px; font: 13px Consolas, monospace; }}
pre {{ background: #0c1d1f; color: #cdeee9; padding: 16px; border-radius: 8px; overflow: auto; font: 12.5px/1.5 Consolas, monospace; }}
</style></head><body>
{body}
<p style="color:#6b8380;font-size:12px;margin-top:40px">Generated by GhostBug.</p>
</body></html>
"""
