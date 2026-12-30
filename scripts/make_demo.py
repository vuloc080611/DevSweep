"""Record assets/demo.gif from real commands run on a throwaway folder.

Usage (Linux or macOS):
    pip install -e . pyte pillow
    python scripts/make_demo.py --font /path/to/DejaVuSansMono.ttf
"""

from __future__ import annotations

import argparse
import os
import pty
import subprocess
import sys
import tempfile
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont

COLUMNS, ROWS = 92, 17
SIZE = 17
BACKGROUND = "#11151c"
COLOURS = {
    "default": "#d5dbe5", "black": "#6b7686", "red": "#ff7a7a", "green": "#7bd88f",
    "brown": "#ffd166", "yellow": "#ffd166", "blue": "#7cb7ff", "magenta": "#d59bff",
    "cyan": "#6fd6e0", "white": "#ffffff",
}
SCENES: tuple[tuple[str, int], ...] = (
    ("devsweep plan .", 5200),
    ("devsweep apply --yes", 4200),
    ("devsweep undo", 2400),
    ("devsweep rules --explain novel/build", 3800),
)


def make_projects(root: Path) -> None:
    """Three ordinary projects and one folder that only looks like build output."""
    files = {
        "shop-web/package.json": 40, "shop-web/pnpm-lock.yaml": 10,
        "shop-web/node_modules/next/index.js": 412_000_000,
        "shop-web/dist/app.js": 9_000_000,
        "shop-api/pom.xml": 40, "shop-api/target/classes/App.class": 186_000_000,
        "thesis-ml/uv.lock": 10, "thesis-ml/.venv/pyvenv.cfg": 10,
        "thesis-ml/.venv/lib/torch.so": 938_000_000,
        "novel/build/chapter1.docx": 80_000,
        "invoices/package.json": 40, "invoices/dist/2026-signed.pdf": 90_000,
    }
    for name, size in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            handle.truncate(size)


def run(command: str, cwd: Path, env: dict[str, str]) -> str:
    """Run in a pseudo terminal so that colours and widths are the real ones."""
    parent, child = pty.openpty()
    process = subprocess.Popen(command.split(), cwd=cwd, env=env, stdout=child, stderr=child)
    os.close(child)
    output = b""
    while True:
        try:
            chunk = os.read(parent, 65536)
        except OSError:
            break
        if not chunk:
            break
        output += chunk
    process.wait()
    return output.decode("utf-8", "replace")


class Camera:
    """Draws a terminal screen."""

    def __init__(self, font: Path) -> None:
        self.font = ImageFont.truetype(str(font), SIZE)
        self.cell_width = self.font.getlength("M")
        self.cell_height = SIZE + 6
        self.size = (int(self.cell_width * COLUMNS) + 40, self.cell_height * ROWS + 32)

    def shoot(self, screen: pyte.Screen) -> Image.Image:
        image = Image.new("RGB", self.size, BACKGROUND)
        draw = ImageDraw.Draw(image)
        for row in range(ROWS):
            for column in range(COLUMNS):
                cell = screen.buffer[row][column]
                if cell.data.strip():
                    colour = COLOURS.get(cell.fg, f"#{cell.fg}" if len(cell.fg) == 6 else "#d5dbe5")
                    where = (20 + column * self.cell_width, 16 + row * self.cell_height)
                    draw.text(where, cell.data, font=self.font, fill=colour)
        return image


def main() -> None:
    """Record every scene and write the GIF."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("assets/demo.gif"))
    options = parser.parse_args()
    camera = Camera(options.font)
    frames: list[Image.Image] = []
    times: list[int] = []

    with tempfile.TemporaryDirectory(prefix="demo-") as folder:
        root = Path(folder) / "projects"
        make_projects(root)
        env = {
            **os.environ, "COLUMNS": str(COLUMNS), "LINES": str(ROWS), "TERM": "xterm-256color",
            "DEVSWEEP_HOME": str(Path(folder) / "state"), "DEVSWEEP_LANG": "en",
            "DEVSWEEP_ALLOW_AGENT": "1",
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        }
        for command, hold in SCENES:
            screen = pyte.Screen(COLUMNS, ROWS)
            stream = pyte.Stream(screen)
            stream.feed("\x1b[32m$\x1b[0m ")
            for index in range(0, len(command), 3):
                stream.feed(command[index : index + 3])
                frames.append(camera.shoot(screen))
                times.append(70)
            output = run(command, root, env)
            stream.feed("\r\n" + output)
            frames.append(camera.shoot(screen))
            times.append(hold)

    palette = [frame.quantize(colors=48) for frame in frames]
    options.output.parent.mkdir(parents=True, exist_ok=True)
    palette[0].save(
        options.output, save_all=True, append_images=palette[1:], duration=times, loop=0, optimize=True
    )
    print(f"{options.output}: {options.output.stat().st_size // 1024} KB, {len(frames)} frames")


if __name__ == "__main__":
    main()
