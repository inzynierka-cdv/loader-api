import re
import unicodedata
from typing import Any

from app.core.contracts import ParserLayout


def normalise_header(value: Any) -> str:
    """Lower-case, single spaces, no trailing footnote marks: `Budżet konkursu\\n (mln PLN)*` is comparable."""
    text = unicodedata.normalize("NFC", str(value if value is not None else "")).casefold()
    text = re.sub(r"[\s\u00a0]+", " ", text).strip()
    return text.rstrip("*").strip()


def match_layout(
    header: list[Any], layouts: list[ParserLayout]
) -> tuple[ParserLayout, dict[str, int]] | None:
    """The first layout whose required columns are all found in the header, with the column positions."""
    normalised = [normalise_header(cell) for cell in header]
    for layout in layouts:
        positions: dict[str, int] = {}
        for column, aliases in layout.columns.items():
            wanted = [normalise_header(alias) for alias in aliases]
            index = next((i for i, cell in enumerate(normalised) if cell and any(cell.startswith(w) for w in wanted)), None)
            if index is not None and index not in positions.values():
                positions[column] = index
        if all(column in positions for column in layout.required):
            return layout, positions
    return None


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())
