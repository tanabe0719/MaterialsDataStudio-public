"""Static guard for Qt UI typography. No Qt runtime or sample data needed."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/materials_data_studio"
OVERRIDE = re.compile(r"font-(?:size|weight|family)\s*:|\.(?:setPointSizeF?|setPixelSize|setWeight|setBold|setFamily)\(")
# Exact drawing operations, never a directory-wide exemption for a feature.
EXCEPTIONS = {
    ("modules/ppms/bridge_diagram.py", "font.setPixelSize(13)"),
    ("tools/graph_drawing.py", "font.setPixelSize(23)"),
    ("ui/style_inputs.py", "font.setPointSize(12)"),  # marker preview pixmap
    ("modules/ppms/bridge_diagram.py", "font.setBold(True)"),  # diagram labels
    ("tools/graph_tables.py", "font.setBold(bool(bits & 1))"),  # user table formatting
}


def violations():
    paths = [path for folder in ("ui", "modules", "tools") for path in (SRC / folder).rglob("*.py")]
    for path in sorted(paths):
        name = path.relative_to(SRC).as_posix()
        if name in {"ui/typography.py", "ui/theme.py"}:
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if OVERRIDE.search(line) and (name, line.strip()) not in EXCEPTIONS:
                yield f"{name}:{i}: use ui.typography for UI text"


if __name__ == "__main__":
    errors = list(violations())
    if errors:
        raise SystemExit("\n".join(errors))
    print("Qt typography checks passed.")
