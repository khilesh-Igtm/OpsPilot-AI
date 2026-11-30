from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.db.database import get_database

router = APIRouter()


class ReadinessStatus(BaseModel):
    status: Literal["ok", "unavailable", "timeout"]


@router.get(
    "/ready",
    summary="Check PostgreSQL connectivity",
    responses={503: {"model": ReadinessStatus, "description": "Database unavailable"}},
)
async def ready(request: Request, response: Response) -> ReadinessStatus:
    response.headers["Cache-Control"] = "no-store"
    database = get_database(request)
    if database is not None:
        try:
            await database.check_connectivity()
        except TimeoutError:
            response.status_code = 503
            return ReadinessStatus(status="timeout")
        except SQLAlchemyError:
            pass
        else:
            return ReadinessStatus(status="ok")

    response.status_code = 503
    return ReadinessStatus(status="unavailable")
