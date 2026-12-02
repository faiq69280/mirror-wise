"""Request shapes. FastAPI validates incoming JSON against these and rejects anything else."""
from pydantic import BaseModel, Field


class LessonRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=160)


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
    cutoff: str = Field(default="", max_length=400)     # the phrase it was cut off after
    items: list[BoardItem] = Field(default_factory=list, max_length=60)        # named things on the board
    occupied: list[list[int]] = Field(default_factory=list, max_length=100)    # every drawn box
    question: str = Field(min_length=1, max_length=500)


