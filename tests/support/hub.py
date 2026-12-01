from pathlib import Path

from quorum.rag.registry import HubArtifact


class ScriptedHub:
    def __init__(self) -> None:
        self.downloads: list[tuple[str, str]] = []

    def resolve_revision(self, artifact: HubArtifact) -> str:
        return artifact.name[0] * 40

    def download(self, artifact: HubArtifact, revision: str, target: Path) -> None:
        self.downloads.append((artifact.name, revision))
        for name in artifact.files:
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes(f"{artifact.name}/{name}".encode())
