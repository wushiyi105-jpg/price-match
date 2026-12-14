"""Typer command line for price-match."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from price_match import __version__
from price_match.domain import ai_settings, store
from price_match.domain.engine import (
    apply_edits,
    build_draft,
    confirm_review,
    run_agent_review,
    run_review,
)
from price_match.domain.gate import GateRejected
from price_match.domain.model import ModelError
from price_match.domain.spec import CaseValidationError, load_case

app = typer.Typer(help="同款比价：重历史价趋势，不做实时比价")
console = Console()


def _db_path() -> Path:
    return Path(os.environ.get("PRICE_MATCH_DB", "price-match.sqlite3"))


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write a model-pending draft."""
    try:
        draft = build_draft(load_case(input_path))
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print("状态：model_pending（尚未调用模型，不构成正式结果）")


@app.command()
def run(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Call the runtime model, run all gates and persist the review."""
    try:
        review = run_review(load_case(input_path))
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelError as exc:
        console.print(f"[red]模型失败，未生成结果：{exc}[/red]")
        raise typer.Exit(3) from exc
    except GateRejected as exc:
        console.print("[red]模型输出未通过门禁，未生成结果：[/red]")
        for failure in exc.report["failures"]:
            console.print(f"  - {failure}")
        raise typer.Exit(4) from exc
    target = db or _db_path()
    conn = store.connect(target)
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]复核完成：{review['review_id']}[/green] 状态 {review['status']}")
    console.print(
        f"报价 {review['hard_facts']['counts']['offers']} 件｜"
        f"候选 {review['hard_facts']['counts']['pool']} 件｜"
        f"推荐 {review['model_output']['comparison']['pick']['offer_id']}"
    )


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Model-driven tool loop: query evidence first, then produce the card."""
    try:
        review = run_agent_review(load_case(input_path))
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelError as exc:
        console.print(f"[red]模型失败，未生成结果：{exc}[/red]")
        raise typer.Exit(3) from exc
    except GateRejected as exc:
        console.print("[red]模型输出未通过门禁，未生成结果：[/red]")
        for failure in exc.report["failures"]:
            console.print(f"  - {failure}")
        raise typer.Exit(4) from exc
    conn = store.connect(db or _db_path())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]代理复核完成：{review['review_id']}[/green]")
    console.print(review["plan_explanation"])


@app.command()
def show(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    as_json: Annotated[bool, typer.Option("--json")] = False,
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Show a stored review as card markdown or raw JSON."""
    conn = store.connect(db or _db_path())
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        console.print(f"[red]未找到复核：{review_id}[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(review, ensure_ascii=False))
    else:
        console.print(review["card_markdown"])


@app.command()
def edit(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Edit only the pick wording, then re-run every gate."""
    edits = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(edits, dict) or not set(edits) <= {"reasons", "cautions"}:
        console.print("[red]改写文件只允许 reasons / cautions[/red]")
        raise typer.Exit(2)
    conn = store.connect(db or _db_path())
    try:
        review = store.get_review(conn, review_id)
        if review is None:
            console.print(f"[red]未找到复核：{review_id}[/red]")
            raise typer.Exit(1)
        try:
            updated = apply_edits(review, edits.get("reasons"), edits.get("cautions"))
        except GateRejected as exc:
            console.print("[red]改写后未通过门禁：[/red]")
            for failure in exc.report["failures"]:
                console.print(f"  - {failure}")
            raise typer.Exit(4) from exc
        store.save_review(conn, updated)
    finally:
        conn.close()
    console.print(f"[green]已更新：{updated['review_id']}[/green]（edited）")


@app.command()
def confirm(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Confirm a validated review after re-checking every digest."""
    conn = store.connect(db or _db_path())
    try:
        review = store.get_review(conn, review_id)
        if review is None:
            console.print(f"[red]未找到复核：{review_id}[/red]")
            raise typer.Exit(1)
        try:
            confirmed = confirm_review(review)
        except ValueError as exc:
            console.print(f"[red]确认失败：{exc}[/red]")
            raise typer.Exit(4) from exc
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    console.print(f"[green]已确认：{confirmed['review_id']}[/green]")


@app.command()
def export(
    review_id: Annotated[str, typer.Option("--review-id", "-r")],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Export the comparison card as Markdown."""
    conn = store.connect(db or _db_path())
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        console.print(f"[red]未找到复核：{review_id}[/red]")
        raise typer.Exit(1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(review["card_markdown"] + "\n", encoding="utf-8")
    console.print(f"[green]已导出：{out}[/green]")


@app.command()
def doctor() -> None:
    """Report package, sample and model configuration availability."""
    sample = Path(__file__).resolve().parents[2] / "examples" / "price-match-case.json"
    console.print(f"package=price_match version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    view = ai_settings.settings_view()
    configured = bool(view["base_url"] and view["model"])
    console.print(f"model={'configured' if configured else 'missing'}")
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
