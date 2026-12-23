"""Writes docs/kicad-fields.md from the field list in boardwave/parts.py."""
import sys
from pathlib import Path

root = Path(__file__).parent.parent
sys.path.insert(0, str(root))
from boardwave.parts import fields_page

(root / "docs/kicad-fields.md").write_text(fields_page())
