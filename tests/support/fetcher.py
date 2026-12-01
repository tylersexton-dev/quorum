from pathlib import Path


class ScriptedFetcher:
    def __init__(self, bodies: dict[str, bytes]) -> None:
        self.bodies = dict(bodies)
        self.downloads: list[str] = []

    def download(self, url: str, target: Path) -> None:
        self.downloads.append(url)
        target.write_bytes(self.bodies[url])
