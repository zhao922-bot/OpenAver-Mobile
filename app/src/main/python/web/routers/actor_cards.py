"""Transactional, device-local card editor. No network or sidecar I/O."""
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictStr

from core import mobile_actor_cards as cards

router = APIRouter(prefix="/cards")


class CardChange(BaseModel):
    name: StrictStr
    revision: StrictStr


class GradeRequest(BaseModel):
    name: StrictStr
    tier: StrictStr


class CardEdit(CardChange):
    primary: Optional[StrictStr] = None
    aliases: Optional[list[StrictStr]] = None
    locked: Optional[list[StrictStr]] = None
    fields: dict[str, StrictStr] = Field(default_factory=dict)


class CardPair(BaseModel):
    name: StrictStr
    other: StrictStr


class CardMerge(CardChange):
    other: StrictStr


def _result(op, *args):
    try:
        return op(*args)
    except cards.CardError as exc:
        return JSONResponse(dict(success=False, code=exc.code, field=exc.field), status_code=exc.status)


@router.get('/info')
def info(name: str):
    return _result(cards.info, name)


@router.post('/grade')
def set_grade(request: GradeRequest):
    return _result(cards.grade, request.name, request.tier)


@router.get('/duplicates')
def duplicates():
    return _result(cards.duplicates)


@router.get('/choices')
def choices():
    return _result(cards.choices)


@router.post('/edit')
def edit(request: CardEdit):
    return _result(cards.edit, request)


@router.post('/preview')
def preview(request: CardPair):
    return _result(cards.preview, request.name, request.other)


@router.post('/merge')
def merge(request: CardMerge):
    return _result(cards.merge, request)


@router.post('/undo')
def undo(request: CardChange):
    return _result(cards.undo, request)
