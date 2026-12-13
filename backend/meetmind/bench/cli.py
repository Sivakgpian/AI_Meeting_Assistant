"""`meetmind bench ...` commands."""

from __future__ import annotations

from pathlib import Path

import typer

app = typer.Typer(
    help="Benchmarks: accuracy and speed of the processing pipeline", no_args_is_help=True
)


@app.command("list")
def list_datasets() -> None:
    """Show the available datasets and whether their files are present."""
    from meetmind.bench.datasets import DATASETS

    for ds in DATASETS.values():
        ok = ds.audio.is_file() and ds.reference.is_file()
        typer.echo(f"{ds.name:<22} {'ready' if ok else 'missing files':<14} {ds.description}")


@app.command("build-ami")
def build_ami(
    zip_path: Path | None = typer.Option(
        None, "--zip", help="ami_public_manual_1.6.2.zip (default: vendor/datasets/ami/)"
    ),
) -> None:
    """Rebuild the committed AMI reference transcripts and RTTMs from the manual annotations."""
    from meetmind.bench.ami import build_window_reference
    from meetmind.bench.datasets import AMI_ZIP, DATASETS
    from meetmind.bench.references import render_rttm, save_reference

    source = zip_path or AMI_ZIP
    if not source.is_file():
        raise typer.BadParameter(
            f"{source} not found; download ami_public_manual_1.6.2.zip from "
            "https://groups.inf.ed.ac.uk/ami/download/ into vendor/datasets/ami/"
        )
    for ds in DATASETS.values():
        if ds.ami_window is None:
            continue
        meeting, start, end = ds.ami_window
        uri = ds.reference.name.removesuffix(".ref.json")
        ref, turns = build_window_reference(source, meeting, start, end, uri)
        save_reference(ref, ds.reference)
        if ds.rttm is not None:
            ds.rttm.write_text(render_rttm(uri, turns), encoding="utf-8")
        typer.echo(
            f"{ds.name}: {len(ref.words)} words ({sum(w.truncated for w in ref.words)} truncated), "
            f"{len(turns)} speech turns, {len({w.speaker for w in ref.words})} speakers"
        )


@app.command("run")
def run(
    dataset: str = typer.Option(..., "--dataset", "-d", help="Dataset name (see `bench list`)"),
    asr_model: str | None = typer.Option(None, help="onnx-asr model id (default: MM_ASR_MODEL)"),
    quantization: str | None = typer.Option(
        None,
        help="onnx-asr quantization, e.g. int8; 'none' for fp32 (default: MM_ASR_QUANTIZATION)",
    ),
    diar: bool = typer.Option(False, "--diar/--no-diar", help="Run diarization + alignment"),
    glossary: bool = typer.Option(True, "--glossary/--no-glossary", help="Score the glossary"),
    out_dir: Path | None = typer.Option(None, help="Report directory (default benchmarks/reports)"),
) -> None:
    """Run the pipeline on a dataset and write a JSON + Markdown report."""
    from meetmind.bench.datasets import REPORTS_DIR, get_dataset
    from meetmind.bench.report import write_report
    from meetmind.bench.runner import BenchConfig, run_benchmark
    from meetmind.core.settings import get_settings

    settings = get_settings()
    ds = get_dataset(dataset)
    quant = settings.asr_quantization if quantization is None else quantization
    config = BenchConfig(
        asr_backend=settings.asr_backend,
        asr_model=asr_model or settings.asr_model,
        quantization=None if quant in (None, "", "none", "fp32") else quant,
        diarization=diar,
        diar_backend=settings.diar_backend,
        max_chunk_s=settings.asr_max_chunk_s,
        overlap_s=settings.asr_overlap_s,
        batch_size=settings.asr_batch_size,
        glossary=glossary,
    )
    typer.echo(f"Benchmark {ds.name} with {config.slug()}")
    result = run_benchmark(ds, config, echo=typer.echo)
    json_path, md_path = write_report(result, out_dir or REPORTS_DIR, config.slug())
    sc = result["scores"]
    typer.echo(f"WER {sc['asr']['wer']:.4f}  CER {sc['asr']['cer']:.4f}")
    if "diarization" in sc:
        typer.echo(f"DER {sc['diarization']['der']:.4f}  JER {sc['diarization']['jer']:.4f}")
    typer.echo(f"Reports: {json_path}\n         {md_path}")


@app.command("rescore")
def rescore(
    reports: list[Path] = typer.Argument(..., help="Report .json files written by `bench run`"),
) -> None:
    """Re-apply the current glossary engine and scoring to stored hypotheses (no audio run);
    rewrites each report's .json and .md in place. Timings and diarization stay as measured."""
    import json

    from meetmind.bench.datasets import get_dataset
    from meetmind.bench.report import render_markdown
    from meetmind.bench.runner import rescore_report

    for path in reports:
        result = json.loads(path.read_text(encoding="utf-8"))
        if "words" not in result.get("hypothesis", {}):
            typer.echo(f"{path}: no stored hypothesis words (older report), skipped")
            continue
        new = rescore_report(result, get_dataset(result["dataset"]["name"]))
        path.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n", "utf-8")
        path.with_suffix(".md").write_text(render_markdown(new), "utf-8")
        sc = new["scores"]
        after = sc.get("terms_after_glossary", {})
        wer_after = sc.get("asr_after_glossary", {}).get("wer")
        typer.echo(
            f"{path.name}: WER {sc['asr']['wer']:.4f} -> {wer_after}"
            f", terms {sc['terms_before_glossary']['accuracy']} -> {after.get('accuracy')}"
            f" ({after.get('false_insertions')} false insertions)"
        )
