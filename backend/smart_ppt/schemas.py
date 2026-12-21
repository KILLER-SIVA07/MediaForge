from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .analyzer import numeric_value


Template = Literal[
    'cinematic_title', 'education_intro', 'definition', 'bullets', 'flowchart', 'process', 'timeline',
    'comparison', 'bar_chart', 'pie_chart', 'statistics', 'mathematics', 'science', 'architecture',
    'network', 'stack', 'queue', 'binary_tree', 'relationships', 'summary',
]
Theme = Literal['midnight', 'paper', 'forest']
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=87)]
Speech = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=620)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class SlideFinding(Contract):
    summary: str = Field(min_length=1, max_length=300)
    facts: list[Short] = Field(max_length=6)
    visual: str = Field(max_length=190)


class DeckOutline(Contract):
    title: Short
    category: Short
    theme: Theme
    structure: str = Field(min_length=1, max_length=490)


class Beat(Contract):
    label: Short
    narration: Speech


class SceneDraft(Contract):
    topic: Short
    template: Template
    beats: list[Beat] = Field(min_length=1, max_length=5)


class SlidePlan(Contract):
    scenes: list[SceneDraft] = Field(min_length=1, max_length=3)


Action = Literal['reveal', 'highlight', 'grow_chart', 'orbital_motion', 'draw_triangle', 'draw_squares',
                 'plot', 'request', 'process', 'respond', 'create_stack', 'push', 'pop',
                 'create_queue', 'enqueue', 'dequeue', 'insert_node', 'draw_connection']


class VisualAction(Contract):
    type: Action
    label: Short
    example: bool = False


class Segment(Contract):
    narration: Speech
    visual_action: VisualAction
    narration_origin: Literal['director', 'template'] = 'director'


class Scene(Contract):
    scene_id: int = Field(ge=1)
    source_slides: list[Annotated[int, Field(ge=1, le=35)]] = Field(min_length=1, max_length=35)
    topic: Short
    template: Template
    transition: Literal['fade'] = 'fade'
    segments: list[Segment] = Field(min_length=1, max_length=5)
    data_labels: list[str] = Field(default_factory=list, max_length=6)
    data_values: list[str] = Field(default_factory=list, max_length=6)
    data_title: str = ''
    picture: int | None = Field(default=None, ge=1)
    demonstration: Literal['none', 'orbit', 'pythagoras', 'linear', 'square', 'sine'] = 'none'

    @model_validator(mode='after')
    def valid_chart(self):
        if self.template in {'bar_chart','pie_chart'}:
            numbers = [numeric_value(value) for value in self.data_values]
            if not numbers or len(numbers)!=len(self.data_labels) or None in numbers:
                raise ValueError('Charts require matching source labels and valid exact values.')
            if self.template=='pie_chart' and (min(numbers)<0 or sum(numbers)<=0):
                raise ValueError('Pie charts require nonnegative source values with a positive total.')
        return self


class Storyboard(Contract):
    project_title: Short
    category: Short
    theme: Theme
    language: Literal['en', 'ta', 'hi']
    scenes: list[Scene] = Field(min_length=1, max_length=210)
