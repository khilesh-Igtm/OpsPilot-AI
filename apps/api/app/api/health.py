from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class HealthStatus(BaseModel):
    status: Literal["ok"]


@router.get("/health", summary="Check API process liveness")
async def health() -> HealthStatus:
    return HealthStatus(status="ok")
