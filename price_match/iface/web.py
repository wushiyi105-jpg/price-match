"""FastAPI entry point for price-match."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from price_match import __version__
from price_match.domain import store
from price_match.domain.engine import apply_edits, build_draft, confirm_review, run_review
from price_match.domain.gate import GateRejected
from price_match.domain.model import ModelError
from price_match.domain.spec import CaseValidationError, canonical_digest

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="同款比价", version=__version__)
templates = Jinja2Templates(directory=str(ROOT / "templates"))


class EditBody(BaseModel):
    reasons: list[str] | None = None
    cautions: list[str] | None = None


def _db_path() -> Path:
    return Path(os.environ.get("PRICE_MATCH_DB", "price-match.sqlite3"))


def _db():
    return store.connect(_db_path())


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "同款比价",
            "difference": "重「历史价趋势」，不做实时比价",
            "model_task": "在价格记录与商品属性中确认同款候选并组织可追溯选购比较",
            "artifact": "同款价格比较卡",
            "version": __version__,
        },
    )


@app.get("/sample")
def sample() -> dict[str, Any]:
    return json.loads((ROOT / "examples" / "price-match-case.json").read_text(encoding="utf-8"))


@app.post("/intake")
def intake(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/reviews")
def create_review(case: dict[str, Any]) -> dict[str, Any]:
    try:
        review = run_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=f"模型失败：{exc}") from exc
    except GateRejected as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": "模型输出未通过门禁", "failures": exc.report["failures"]},
        ) from exc
    conn = _db()
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    return {
        "review_id": review["review_id"],
        "status": review["status"],
        "card": review["card_markdown"],
    }


@app.get("/reviews")
def list_reviews() -> list[dict[str, Any]]:
    conn = _db()
    try:
        return store.list_reviews(conn)
    finally:
        conn.close()


@app.get("/reviews/{review_id}")
def get_review(review_id: str) -> dict[str, Any]:
    conn = _db()
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        raise HTTPException(status_code=404, detail="review not found")
    return review


@app.get("/reviews/{review_id}/card", response_class=PlainTextResponse)
def get_card(review_id: str) -> str:
    conn = _db()
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        raise HTTPException(status_code=404, detail="review not found")
    return review["card_markdown"]


@app.post("/reviews/{review_id}/edits")
def edit_review(review_id: str, body: EditBody) -> dict[str, Any]:
    conn = _db()
    try:
        review = store.get_review(conn, review_id)
        if review is None:
            raise HTTPException(status_code=404, detail="review not found")
        try:
            updated = apply_edits(review, body.reasons, body.cautions)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except GateRejected as exc:
            raise HTTPException(
                status_code=409,
                detail={"message": "改写后未通过门禁", "failures": exc.report["failures"]},
            ) from exc
        store.save_review(conn, updated)
    finally:
        conn.close()
    return {
        "review_id": updated["review_id"],
        "edited": updated["edited"],
        "card": updated["card_markdown"],
    }


@app.post("/reviews/{review_id}/confirm")
def confirm(review_id: str) -> dict[str, Any]:
    conn = _db()
    try:
        review = store.get_review(conn, review_id)
        if review is None:
            raise HTTPException(status_code=404, detail="review not found")
        try:
            confirmed = confirm_review(review)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    return {"review_id": confirmed["review_id"], "status": confirmed["status"]}


@app.get("/cases/{input_sha}/review")
def review_by_input(input_sha: str) -> dict[str, Any]:
    conn = _db()
    try:
        review = store.get_by_input(conn, input_sha)
    finally:
        conn.close()
    if review is None:
        raise HTTPException(status_code=404, detail="review not found")
    return {"review_id": review["review_id"], "status": review["status"]}


@app.post("/digest")
def digest(case: dict[str, Any]) -> dict[str, str]:
    return {"input_sha256": canonical_digest(case)}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
