from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class SkillStatus(Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    WARNING = "warning"
    SKIPPED = "skipped"


@dataclass
class SkillResult:
    status: SkillStatus
    data: Any = None
    message: str = ""
    errors: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


class BaseSkill(ABC):
    name: str = ""
    description: str = ""
    version: str = "1.0.0"
    required_inputs: list[str] = []
    optional_inputs: list[str] = []

    @abstractmethod
    async def run(self, **kwargs) -> SkillResult:
        pass

    async def validate_inputs(self, **kwargs) -> bool:
        missing = [k for k in self.required_inputs if k not in kwargs]
        if missing:
            raise ValueError(f"Missing required inputs: {missing}")
        return True

    def describe(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "required_inputs": self.required_inputs,
            "optional_inputs": self.optional_inputs,
        }
