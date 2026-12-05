"""Reproduce the UVIL README walkthrough and optionally generate demo assets.

Runs the end-to-end CLI flow in a fresh state directory:
1. `uvil init`
2. `uvil check corpora/boogie/mod_reasoning.bpl`
3. `uvil check corpora/boogie/refutable_bounds.bpl` (+ render I6 counterexample)
4. `uvil check-lean corpora/boogie/mod_reasoning.bpl --timeout-s 60` (skip-if-absent)
5. `uvil attest <proof_id>`
6. `uvil check corpora/boogie/mod_reasoning.bpl --incremental` (twice)
7. `uvil ledger verify`
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROOF_RE = re.compile(r"uvil:proof@1:[0-9a-f]{64}")


def _uvil_cmd() -> list[str]:
    exe = Path(sys.executable).parent / ("uvil.exe" if os.name == "nt" else "uvil")
    if exe.exists():
        return [str(exe)]
    return [sys.executable, "-m", "uvil.cli.main"]


def _run_step(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("COLUMNS", "96")
    return subprocess.run(
        [*_uvil_cmd(), *args],
        cwd=str(cwd),
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )


def _find_latest_cex(state: Path) -> str | None:
    objects_dir = state / "objects"
    if not objects_dir.exists():
        return None
    for path in sorted(objects_dir.glob("*/*")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("kind") == "valuation":
            return f"uvil:counterexample@1:{path.name}"
    return None


def _normalize_output(text: str, state: Path) -> str:
    return text.replace(str(state), ".uvil").rstrip("\n")


def run_walkthrough() -> list[tuple[str, str]]:
    """Execute the walkthrough in a fresh temp state dir; return (cmd, output) pairs."""
    state = Path(tempfile.mkdtemp(prefix="uvil-repro-"))
    steps: list[tuple[str, str]] = []
    try:
        r_init = _run_step(["init", "--state", str(state)], REPO_ROOT)
        steps.append(("uvil init", _normalize_output(r_init.stdout, state)))

        r_ok = _run_step(
            ["check", "corpora/boogie/mod_reasoning.bpl", "--state", str(state)],
            REPO_ROOT,
        )
        steps.append(("uvil check corpora/boogie/mod_reasoning.bpl", r_ok.stdout.rstrip("\n")))

        r_ref = _run_step(
            ["check", "corpora/boogie/refutable_bounds.bpl", "--state", str(state)],
            REPO_ROOT,
        )
        steps.append(("uvil check corpora/boogie/refutable_bounds.bpl", r_ref.stdout.rstrip("\n")))

        cex_ref = _find_latest_cex(state)
        if cex_ref is not None:
            r_cex = _run_step(
                ["render", cex_ref, "--form", "human", "--state", str(state)],
                REPO_ROOT,
            )
            short_cex = cex_ref[:34] + "..."
            steps.append((f"uvil render {short_cex} --form human", r_cex.stdout.rstrip("\n")))

        r_lean = _run_step(
            [
                "check-lean",
                "corpora/boogie/mod_reasoning.bpl",
                "--timeout-s",
                "60",
                "--state",
                str(state),
            ],
            REPO_ROOT,
        )
        steps.append(
            (
                "uvil check-lean corpora/boogie/mod_reasoning.bpl --timeout-s 60",
                r_lean.stdout.rstrip("\n"),
            )
        )

        m = PROOF_RE.search(r_lean.stdout)
        if m is not None:
            proof_id = m.group(0)
            r_att = _run_step(["attest", proof_id, "--state", str(state)], REPO_ROOT)
            steps.append((f"uvil attest {proof_id[:28]}...", r_att.stdout.rstrip("\n")))

        for _ in range(2):
            r_inc = _run_step(
                [
                    "check",
                    "corpora/boogie/mod_reasoning.bpl",
                    "--incremental",
                    "--state",
                    str(state),
                ],
                REPO_ROOT,
            )
            steps.append(
                (
                    "uvil check corpora/boogie/mod_reasoning.bpl --incremental",
                    r_inc.stdout.rstrip("\n"),
                )
            )

        r_led = _run_step(["ledger", "verify", "--state", str(state)], REPO_ROOT)
        steps.append(("uvil ledger verify", r_led.stdout.rstrip("\n")))
    finally:
        shutil.rmtree(state, ignore_errors=True)
    return steps


def write_cast(steps: list[tuple[str, str]], out_path: Path) -> None:
    """Write a deterministic asciinema v2 `.cast` file from the captured steps."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "version": 2,
        "width": 96,
        "height": 34,
        "timestamp": 1796489341,
        "title": "UVIL walkthrough: init -> check -> refuted+cex -> check-lean -> attest",
        "env": {"SHELL": "/bin/sh", "TERM": "xterm-256color"},
    }
    events: list[str] = [json.dumps(header)]
    t = 0.2
    for cmd, out in steps[
        :6
    ]:  # 30s core walkthrough (init -> check -> refuted+cex -> lean -> attest)
        prompt = f"\x1b[1;36m$\x1b[0m {cmd}\r\n"
        events.append(json.dumps([round(t, 2), "o", prompt]))
        t += 0.6
        for line in out.splitlines():
            events.append(json.dumps([round(t, 2), "o", line + "\r\n"]))
            t += 0.08
        t += 0.8
    out_path.write_text("\n".join(events) + "\n", encoding="utf-8")


def write_svg(steps: list[tuple[str, str]], out_path: Path) -> None:
    """Render a crisp dark-terminal SVG from the 5-step walkthrough."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, str]] = []
    for cmd, out in steps[:6]:
        rows.append(("cmd", f"$ {cmd}"))
        for line in out.splitlines():
            kind = "ok" if ("discharged" in line or "ok" in line or "verified" in line) else "text"
            if "refuted" in line or "semantic-mismatch" in line:
                kind = "warn"
            rows.append((kind, line))

    line_h = 18
    pad_y = 44
    width = 860
    height = pad_y + len(rows) * line_h + 20
    colors = {
        "cmd": "#7dd3fc",
        "ok": "#86efac",
        "warn": "#fca5a5",
        "text": "#e2e8f0",
    }
    svg_lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="UVIL CLI walkthrough">',
        f'  <rect width="{width}" height="{height}" rx="10" fill="#0f172a"/>',
        '  <circle cx="20" cy="18" r="5.5" fill="#ef4444"/>',
        '  <circle cx="38" cy="18" r="5.5" fill="#f59e0b"/>',
        '  <circle cx="56" cy="18" r="5.5" fill="#22c55e"/>',
        '  <text x="80" y="22" fill="#94a3b8" '
        'font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="12">'
        "uvil walkthrough (init -&gt; check -&gt; refuted+cex -&gt; "
        "check-lean -&gt; attest)</text>",
    ]
    y = pad_y
    for kind, text in rows:
        clipped = text[:106]
        svg_lines.append(
            f'  <text x="18" y="{y}" fill="{colors[kind]}" xml:space="preserve" '
            f'font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="12.5">'
            f"{html.escape(clipped)}</text>"
        )
        y += line_h
    svg_lines.append("</svg>")
    out_path.write_text("\n".join(svg_lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Reproduce UVIL README walkthrough.")
    parser.add_argument(
        "--write-assets",
        action="store_true",
        help="Write docs/assets/demo.cast and docs/assets/demo.svg",
    )
    args = parser.parse_args()
    steps = run_walkthrough()
    for cmd, out in steps:
        print(f"$ {cmd}")
        print(out)
        print()
    if args.write_assets:
        assets = REPO_ROOT / "docs" / "assets"
        write_cast(steps, assets / "demo.cast")
        write_svg(steps, assets / "demo.svg")
        print(f"wrote {assets / 'demo.cast'} and {assets / 'demo.svg'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
