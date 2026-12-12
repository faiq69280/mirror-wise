"""Request shapes. FastAPI validates incoming JSON against these and rejects anything else."""
import base64
import binascii
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Level = Literal["beginner", "intermediate"]
PLAN_LIMIT = 6000  # characters of plan a question can carry back (the page cuts it to the same)


class Picture(BaseModel):
    """A picture the lesson teaches from: base64 data, already shrunk by the browser."""
    media_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"]
    data: str = Field(min_length=100, max_length=8_000_000)  # about 6 MB once decoded

    @field_validator("data")
    @classmethod
    def _is_base64(cls, v: str) -> str:
        try:
            base64.b64decode(v, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("picture data is not valid base64")
        return v


class LessonRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=160)
    level: Level = "intermediate"
    picture: Picture | None = None


class RelatedRequest(BaseModel):
    """For the "before this" and "next" topics shown beside a lesson."""
    topic: str = Field(min_length=1, max_length=160)
    level: Level = "intermediate"
    plan: str = Field(default="", max_length=PLAN_LIMIT)


class BoardItem(BaseModel):
    id: str = Field(max_length=40)
    kind: str = Field(max_length=20)
    text: str = Field(default="", max_length=80)
    box: list[int] = Field(min_length=4, max_length=4)  # x, y, w, h


class AnswerRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=160)
    outline: list[str] = Field(default_factory=list, max_length=8)
    step: str = Field(default="", max_length=120)
    said: str = Field(default="", max_length=4000)      # what the tutor has said so far
    will_resume: bool = True
    plan: str = Field(default="", max_length=PLAN_LIMIT)   # the lesson's own plan (line 1)
    cutoff: str = Field(default="", max_length=400)     # phrase possibly heard in part
    items: list[BoardItem] = Field(default_factory=list, max_length=60)        # named things on the board
    occupied: list[list[int]] = Field(default_factory=list, max_length=100)    # every drawn box
    question: str = Field(min_length=1, max_length=500)
    level: Level = "intermediate"
    picture: Picture | None = None


