from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from skills.base import SkillResult, SkillStatus

console = Console()

STATUS_STYLES = {
    SkillStatus.SUCCESS: "bold green",
    SkillStatus.FAILURE: "bold red",
    SkillStatus.WARNING: "bold yellow",
    SkillStatus.SKIPPED: "dim",
}


def print_result(result: SkillResult):
    style = STATUS_STYLES.get(result.status, "")
    console.print(f"\n[{style}]{result.status.value.upper()}[/{style}]: {result.message}")
    if result.data:
        console.print_json(data=result.data)
    if result.errors:
        for err in result.errors:
            console.print(f"  [red]Error:[/red] {err}")
    if result.suggestions:
        for sug in result.suggestions:
            console.print(f"  [cyan]Suggestion:[/cyan] {sug}")


def print_skills_table(skills: list[dict]):
    table = Table(title="Available Skills")
    table.add_column("Name", style="bold cyan")
    table.add_column("Description")
    table.add_column("Version", style="dim")
    for s in skills:
        table.add_row(s["name"], s["description"], s.get("version", ""))
    console.print(table)


def print_agent_result(result: dict):
    status = result.get("status", "unknown")
    style = "bold green" if status == "complete" else "bold yellow"
    console.print(Panel(
        f"[{style}]Status: {status}[/{style}]\n\n{result.get('summary', '')}",
        title="Agent Result",
    ))
    if result.get("findings"):
        console.print("\n[bold]Findings:[/bold]")
        for f in result["findings"]:
            console.print(f"  - {f}")
    if result.get("recommendations"):
        console.print("\n[bold]Recommendations:[/bold]")
        for r in result["recommendations"]:
            console.print(f"  - {r}")


def print_error(msg: str):
    console.print(f"[bold red]Error:[/bold red] {msg}")


def print_success(msg: str):
    console.print(f"[bold green]{msg}[/bold green]")
