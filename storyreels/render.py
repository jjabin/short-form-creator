"""Makes the video for a new story, exactly as the editor would first show it."""

from pathlib import Path

from . import compose, edit
from .story import Story


def render(story: Story, account, output: Path, narrator, seed: int) -> float:
    """Render a story to `output`. Returns its length in seconds."""
    project = edit.from_story(story, account, seed)
    return compose.export(project, edit.Library(account), output, narrator)
