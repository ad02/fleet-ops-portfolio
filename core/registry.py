import importlib
from pathlib import Path
from skills.base import BaseSkill
from core.errors import SkillNotFoundError
from core.logger import get_logger

log = get_logger("registry")


class SkillRegistry:
    """Discovers, registers, and provides access to skills."""

    def __init__(self):
        self._skills: dict[str, BaseSkill] = {}

    def register(self, skill: BaseSkill, namespace: str | None = None):
        name = f"{namespace}.{skill.name}" if namespace else skill.name
        skill.name = name
        self._skills[name] = skill
        log.debug(f"Registered skill: {name}")

    def get(self, name: str) -> BaseSkill:
        if name not in self._skills:
            raise SkillNotFoundError(name, list(self._skills.keys()))
        return self._skills[name]

    def list_skills(self, domain: str | None = None, project: str | None = None) -> list[dict]:
        results = []
        for name, skill in self._skills.items():
            if domain and not name.startswith(domain) and not name.startswith(f"project:{domain}"):
                continue
            if project and not name.startswith(f"project:{project}"):
                continue
            results.append(skill.describe())
        return results

    def discover(self, skills_dir: Path | None = None, projects_dir: Path | None = None):
        if skills_dir is None:
            skills_dir = Path("skills")
        if skills_dir.exists():
            self._discover_from_dir(skills_dir, module_prefix="skills")
        if projects_dir is None:
            projects_dir = Path("projects")
        if projects_dir.exists():
            for project_dir in sorted(projects_dir.iterdir()):
                if not project_dir.is_dir() or project_dir.name.startswith("_"):
                    continue
                project_skills = project_dir / "skills"
                if project_skills.exists():
                    self._discover_from_dir(
                        project_skills,
                        namespace=f"project:{project_dir.name}",
                        module_prefix=f"projects.{project_dir.name}.skills",
                    )

    def _discover_from_dir(self, path: Path, namespace: str | None = None, module_prefix: str = "skills"):
        for py_file in path.glob("*.py"):
            if py_file.name.startswith("_") or py_file.name in ("base.py", "client.py"):
                continue
            self._load_module(f"{module_prefix}.{py_file.stem}", namespace)
        for sub_dir in path.iterdir():
            if not sub_dir.is_dir() or sub_dir.name.startswith("_"):
                continue
            for py_file in sub_dir.glob("*.py"):
                if py_file.name.startswith("_") or py_file.name == "client.py":
                    continue
                self._load_module(f"{module_prefix}.{sub_dir.name}.{py_file.stem}", namespace)

    def _load_module(self, module_path: str, namespace: str | None = None):
        try:
            module = importlib.import_module(module_path)
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, BaseSkill)
                    and attr is not BaseSkill
                    and getattr(attr, "name", "")
                ):
                    self.register(attr(), namespace)
        except Exception as e:
            log.warning(f"Could not load skill module {module_path}: {e}")


# Global registry instance
_global_registry = SkillRegistry()


def get_registry() -> SkillRegistry:
    return _global_registry
