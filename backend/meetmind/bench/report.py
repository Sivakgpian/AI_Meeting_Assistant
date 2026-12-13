"""Benchmark report files: `<date>-<dataset>-<config>.json` (everything) and `.md` (summary)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f} %"


def render_markdown(result: dict[str, Any]) -> str:
    ds, cfg, hw, sc = result["dataset"], result["config"], result["hardware"], result["scores"]
    lines = [
        f"# Benchmark: {ds['name']} / {cfg['asr_model']} ({cfg['quantization'] or 'fp32'})",
        "",
        f"- Started: {result['started_at']}"
        + (
            f"; glossary and scores recomputed {result['rescored_at']} (`bench rescore`)"
            if result.get("rescored_at")
            else ""
        ),
        f"- Audio: `{ds['audio']}` ({ds['duration_s']:.1f} s, {ds['reference_speakers']} "
        f"reference speakers, {ds['reference_words']} reference words)",
        f"- Device: {hw['device']}; CPU: {hw.get('cpu', 'unknown')} ({hw.get('cpu_count')} "
        f"threads); RAM visible: {hw.get('ram_total_mb', '?')} MB; 1-min load average "
        f"{hw.get('loadavg_1m_start', '?')} at start, {hw.get('loadavg_1m_end', '?')} at end",
        f"- ASR: {cfg['asr_backend']} `{cfg['asr_model']}` quantization "
        f"{cfg['quantization'] or 'none'}, chunks <= {cfg['max_chunk_s']} s, overlap "
        f"{cfg['overlap_s']} s",
        f"- Diarization: {cfg['diar_backend'] if cfg['diarization'] else 'off'}",
        "- Packages: " + ", ".join(f"{k} {v}" for k, v in hw.get("packages", {}).items() if v),
        "",
        "## Accuracy",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    asr = sc["asr"]
    lines.append(
        f"| WER | {_pct(asr['wer'])} (S {asr['substitutions']}, D {asr['deletions']}, "
        f"I {asr['insertions']}, N {asr['ref_words']}) |"
    )
    lines.append(f"| CER | {_pct(asr['cer'])} |")
    if "asr_after_glossary" in sc:
        lines.append(f"| WER after glossary correction | {_pct(sc['asr_after_glossary']['wer'])} |")
    ts = sc["timestamps"]
    lines.append(
        f"| Word start within 100 ms / 250 ms | {_pct(ts.get('within_100ms'))} / "
        f"{_pct(ts.get('within_250ms'))} ({ts['matched_words']} matched words, median error "
        f"{ts.get('median_start_error_ms', 'n/a')} ms) |"
    )
    tb = sc["terms_before_glossary"]
    lines.append(
        f"| Term accuracy | {_pct(tb['accuracy'])} ({tb['recognised']}/{tb['occurrences']}, "
        f"{tb['false_insertions']} false insertions) |"
    )
    if "terms_after_glossary" in sc:
        ta = sc["terms_after_glossary"]
        lines.append(
            f"| Term accuracy after glossary | {_pct(ta['accuracy'])} "
            f"({ta['recognised']}/{ta['occurrences']}, {ta['false_insertions']} false "
            "insertions) |"
        )
    if "diarization" in sc:
        d = sc["diarization"]
        lines.append(
            f"| DER (collar {d['collar_s']} s, overlap scored) | {_pct(d['der'])} (FA "
            f"{_pct(d['false_alarm'])}, miss {_pct(d['missed_detection'])}, confusion "
            f"{_pct(d['confusion'])}) |"
        )
        lines.append(f"| JER | {_pct(d['jer'])} |")
        lines.append(
            f"| Speakers (reference / found) | {d['reference_speakers']} / "
            f"{d['hypothesis_speakers']} |"
        )
    if "diarization_error" in sc:
        lines.append(f"| Diarization | not run: {sc['diarization_error']} |")
    lines += [
        "",
        "## Speed and memory (per stage)",
        "",
        "| Stage | Seconds | RTF | Peak RSS (MB) | Details |",
        "|---|---|---|---|---|",
    ]
    for name, st in result["stages"].items():
        extra = {
            k: v
            for k, v in st.items()
            if k not in ("seconds", "rtf", "rss_after_mb", "peak_rss_mb")
        }
        detail = ", ".join(f"{k}={v}" for k, v in extra.items())
        lines.append(
            f"| {name} | {st['seconds']:.2f} | {st['rtf']:.4f} | {st['peak_rss_mb']} | {detail} |"
        )
    lines += [
        "",
        f"RTF of processing stages (model loads excluded): {result['rtf_total_processing']}; "
        f"including loads: {result['rtf_total_with_loads']}. Process peak RSS: "
        f"{result['peak_rss_mb']} MB.",
        "",
    ]
    per_term = sc["terms_before_glossary"].get("per_term", {})
    if per_term:
        after = sc.get("terms_after_glossary", {}).get("per_term", {})
        lines += [
            "## Terms",
            "",
            "| Term | In reference | Recognised | Recognised after glossary | False insertions "
            "(before / after) |",
            "|---|---|---|---|---|",
        ]
        for term, v in per_term.items():
            a = after.get(term, {})
            lines.append(
                f"| {term} | {v['reference']} | {v['recognised']} | {a.get('recognised', '-')} | "
                f"{v['inserted']} / {a.get('inserted', '-')} |"
            )
        lines.append("")
    corrections = sc.get("glossary_corrections") or []
    if corrections:
        lines += ["## Glossary corrections", "", "| Time | Original | Replacement | Score |"]
        lines.append("|---|---|---|---|")
        for c in corrections:
            lines.append(
                f"| {c['start_s']:.2f} s | {c['original']} | {c['replacement']} | {c['score']} |"
            )
        lines.append("")
    return "\n".join(lines)


def write_report(result: dict[str, Any], out_dir: Path, slug: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    date = result["started_at"][:10]
    base = out_dir / f"{date}-{result['dataset']['name']}-{slug}"
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", "utf-8")
    md_path.write_text(render_markdown(result), "utf-8")
    return json_path, md_path
