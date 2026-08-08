"""
kicad_worksheet router — parse and create KiCad worksheet (.kicad_wks) files.

Worksheet files define custom page borders and title blocks for schematics
and PCB layouts. The format is S-expression based, documented at:
https://dev-docs.kicad.org/en/file-formats/sexpr-worksheet/

Operations: parse, info, create, create_title_block, validate.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from ..framework import error, ok, router
from ..utils.validation import validate_file_path

logger = logging.getLogger(__name__)

OPERATIONS = {
    "parse": "Parse a .kicad_wks file and return all objects as structured JSON. Params: input_file.",
    "info": "Get summary info about a worksheet file (version, margins, object counts). Params: input_file.",
    "create": "Create a new .kicad_wks file from a JSON specification. Params: output_file, setup, objects.",
    "create_title_block": "Create a standard title block worksheet (A4/A3/A2/A1/A0 or custom). Params: output_file, paper_size, title, company, revision, date, sheet.",
    "validate": "Validate a .kicad_wks file for structural correctness. Params: input_file.",
}

# Standard paper sizes in mm (width, height)
_PAPER_SIZES = {
    "A0": (841, 1189),
    "A1": (594, 841),
    "A2": (420, 594),
    "A3": (297, 420),
    "A4": (210, 297),
    "A5": (148, 210),
    "USLetter": (215.9, 279.4),
    "USLegal": (215.9, 355.6),
    "A": (215.9, 279.4),
    "B": (279.4, 431.8),
    "C": (431.8, 558.8),
    "D": (558.8, 863.6),
    "E": (863.6, 1117.6),
}


# ---------------------------------------------------------------------------
# S-expression parser (lightweight, tailored for .kicad_wks)
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> list[str]:
    """Tokenize an S-expression string into atoms and parens."""
    # Remove comments (lines starting with ;; or semi-colon outside strings)
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == ";":
            # Skip to end of line
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch in "()":
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            # String literal
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == '"':
                    break
                j += 1
            tokens.append(text[i : j + 1])  # include quotes
            i = j + 1
            continue
        if ch.isspace():
            i += 1
            continue
        # Atom — read until whitespace or paren
        j = i
        while j < n and not text[j].isspace() and text[j] not in "();\"":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def _parse_sexp(tokens: list[str], pos: int = 0) -> tuple[Any, int]:
    """Parse tokens into a nested list structure. Returns (node, next_pos)."""
    if pos >= len(tokens):
        return None, pos
    tok = tokens[pos]
    if tok == "(":
        pos += 1
        children: list[Any] = []
        while pos < len(tokens) and tokens[pos] != ")":
            child, pos = _parse_sexp(tokens, pos)
            if child is not None:
                children.append(child)
        pos += 1  # skip ")"
        return children, pos
    elif tok == ")":
        return None, pos + 1
    else:
        # Strip quotes from strings
        if tok.startswith('"') and tok.endswith('"'):
            return tok[1:-1], pos + 1
        return tok, pos + 1


def _sexp_to_dict(node: list) -> dict[str, Any]:
    """Convert a parsed S-expression node to a dict keyed by first element."""
    if not isinstance(node, list) or len(node) == 0:
        return {}
    result: dict[str, Any] = {}
    key = node[0]
    # If the node is (key value...), extract values
    if isinstance(key, str):
        rest = node[1:]
        if len(rest) == 1 and not isinstance(rest[0], list):
            result[key] = _try_num(rest[0])
        elif len(rest) == 0:
            result[key] = True
        elif all(not isinstance(r, list) for r in rest):
            result[key] = [_try_num(r) for r in rest]
        else:
            # Mixed — could be nested nodes or values
            nested: dict[str, Any] = {}
            values: list = []
            for r in rest:
                if isinstance(r, list) and len(r) > 0 and isinstance(r[0], str):
                    nested.update(_sexp_to_dict(r))
                elif isinstance(r, list):
                    values.append(r)
                else:
                    values.append(_try_num(r))
            result[key] = nested if nested else values
    return result


def _try_num(val: str) -> float | str:
    """Try to convert a string to a number."""
    try:
        if "." in val:
            return float(val)
        return int(val)
    except (ValueError, TypeError):
        return val


# ---------------------------------------------------------------------------
# .kicad_wks parser
# ---------------------------------------------------------------------------

def _parse_worksheet(text: str) -> dict[str, Any]:
    """Parse a .kicad_wks file's text content into a structured dict."""
    tokens = _tokenize(text)
    tree, _ = _parse_sexp(tokens)
    if not isinstance(tree, list) or len(tree) == 0:
        raise ValueError("Not a valid .kicad_wks file (empty parse tree)")
    # Accept both modern (kicad_wks) and legacy (page_layout) root tags
    if tree[0] not in ("kicad_wks", "page_layout"):
        raise ValueError(f"Not a valid .kicad_wks file (unexpected root: {tree[0]})")

    # Record the root tag so callers (e.g. validate) can distinguish the modern
    # `kicad_wks` format from the legacy `page_layout` format (BUG-30).
    result: dict[str, Any] = {"objects": [], "root": tree[0]}

    for child in tree[1:]:
        if not isinstance(child, list) or len(child) == 0:
            continue
        tag = child[0]

        if tag == "version":
            result["version"] = _try_num(child[1]) if len(child) > 1 else None
        elif tag == "generator":
            result["generator"] = child[1] if len(child) > 1 else None
        elif tag == "setup":
            result["setup"] = _parse_setup(child)
        elif tag in ("line", "rect", "polygon", "tbtext", "bitmap"):
            result["objects"].append(_parse_drawing_object(child))

    return result


def _parse_setup(node: list) -> dict[str, Any]:
    """Parse the (setup ...) section."""
    setup: dict[str, Any] = {}
    for child in node[1:]:
        if not isinstance(child, list) or len(child) < 1:
            continue
        tag = child[0]
        if tag == "textsize" and len(child) >= 3:
            setup["text_width"] = _try_num(child[1])
            setup["text_height"] = _try_num(child[2])
        elif tag == "linewidth" and len(child) >= 2:
            setup["line_width"] = _try_num(child[1])
        elif tag == "textlinewidth" and len(child) >= 2:
            setup["text_line_width"] = _try_num(child[1])
        elif tag == "left_margin" and len(child) >= 2:
            setup["left_margin"] = _try_num(child[1])
        elif tag == "right_margin" and len(child) >= 2:
            setup["right_margin"] = _try_num(child[1])
        elif tag == "top_margin" and len(child) >= 2:
            setup["top_margin"] = _try_num(child[1])
        elif tag == "bottom_margin" and len(child) >= 2:
            setup["bottom_margin"] = _try_num(child[1])
    return setup


def _parse_drawing_object(node: list) -> dict[str, Any]:
    """Parse a drawing object (line, rect, polygon, tbtext, bitmap)."""
    obj: dict[str, Any] = {"type": node[0]}

    # For tbtext, the first non-list child after the tag is the text content
    if node[0] == "tbtext" and len(node) > 1 and isinstance(node[1], str):
        obj["text"] = node[1]
        children = node[2:]
    else:
        children = node[1:]

    for child in children:
        if not isinstance(child, list) or len(child) == 0:
            continue
        tag = child[0]

        if tag == "name" and len(child) >= 2:
            obj["name"] = child[1]
        elif tag == "pos":
            obj["pos"] = _parse_point(child)
        elif tag == "start":
            obj["start"] = _parse_point(child)
        elif tag == "end":
            obj["end"] = _parse_point(child)
        elif tag == "font":
            obj["font"] = _parse_font(child)
        elif tag == "repeat" and len(child) >= 2:
            obj["repeat"] = _try_num(child[1])
        elif tag == "incrx" and len(child) >= 2:
            obj["incrx"] = _try_num(child[1])
        elif tag == "incry" and len(child) >= 2:
            obj["incry"] = _try_num(child[1])
        elif tag == "comment" and len(child) >= 2:
            obj["comment"] = child[1]
        elif tag == "rotate" and len(child) >= 2:
            obj["rotate"] = _try_num(child[1])
        elif tag == "linewidth" and len(child) >= 2:
            obj["linewidth"] = _try_num(child[1])
        elif tag == "scale" and len(child) >= 2:
            obj["scale"] = _try_num(child[1])
        elif tag == "justify" and len(child) >= 2:
            obj["justify"] = child[1]
        elif tag == "pts":
            obj["points"] = [_parse_point(pt) for pt in child[1:] if isinstance(pt, list)]
        elif tag == "pngdata":
            obj["has_image"] = True

    return obj


def _parse_point(node: list) -> dict[str, Any]:
    """Parse a (pos/start/end X Y [CORNER]) node."""
    pt: dict[str, Any] = {}
    if len(node) >= 3:
        pt["x"] = _try_num(node[1])
        pt["y"] = _try_num(node[2])
    if len(node) >= 4 and isinstance(node[3], str):
        pt["corner"] = node[3]
    return pt


def _parse_font(node: list) -> dict[str, Any]:
    """Parse a (font ...) node."""
    font: dict[str, Any] = {}
    for child in node[1:]:
        if isinstance(child, list) and len(child) > 0:
            if child[0] == "size" and len(child) >= 3:
                font["width"] = _try_num(child[1])
                font["height"] = _try_num(child[2])
        elif isinstance(child, str):
            if child == "bold":
                font["bold"] = True
            elif child == "italic":
                font["italic"] = True
    return font


# ---------------------------------------------------------------------------
# .kicad_wks serializer
# ---------------------------------------------------------------------------

def _fmt_num(val: float | int) -> str:
    """Format a number for S-expression output."""
    if isinstance(val, int):
        return str(val)
    # Trim trailing zeros
    s = f"{val:.6f}".rstrip("0").rstrip(".")
    return s


def _serialize_worksheet(spec: dict[str, Any]) -> str:
    """Serialize a worksheet specification to .kicad_wks S-expression text."""
    lines: list[str] = []
    lines.append("(kicad_wks")
    lines.append(f"  (version {_fmt_num(spec.get('version', 20231127))})")
    lines.append(f"  (generator \"{spec.get('generator', 'kicad-eda-mcp')}\")")

    # Setup section
    setup = spec.get("setup", {})
    lines.append("  (setup")
    tw = setup.get("text_width", 1.5)
    th = setup.get("text_height", 1.5)
    lines.append(f"    (textsize {_fmt_num(tw)} {_fmt_num(th)})")
    lines.append(f"    (linewidth {_fmt_num(setup.get('line_width', 0.15))})")
    lines.append(f"    (textlinewidth {_fmt_num(setup.get('text_line_width', 0.15))})")
    lines.append(f"    (left_margin {_fmt_num(setup.get('left_margin', 10))})")
    lines.append(f"    (right_margin {_fmt_num(setup.get('right_margin', 10))})")
    lines.append(f"    (top_margin {_fmt_num(setup.get('top_margin', 10))})")
    lines.append(f"    (bottom_margin {_fmt_num(setup.get('bottom_margin', 10))})")
    lines.append("  )")

    # Drawing objects
    for obj in spec.get("objects", []):
        lines.append(_serialize_object(obj))

    lines.append(")")
    return "\n".join(lines) + "\n"


def _serialize_object(obj: dict[str, Any]) -> str:
    """Serialize a single drawing object to S-expression text."""
    obj_type = obj.get("type", "line")
    parts: list[str] = [f"  ({obj_type}"]

    if obj_type == "tbtext":
        parts.append(f"    \"{obj.get('text', '')}\"")

    if "name" in obj:
        parts.append(f"    (name \"{obj['name']}\")")

    if "start" in obj:
        parts.append(_serialize_point("start", obj["start"]))
    if "end" in obj:
        parts.append(_serialize_point("end", obj["end"]))
    if "pos" in obj:
        parts.append(_serialize_point("pos", obj["pos"]))

    if "font" in obj:
        parts.append(_serialize_font(obj["font"]))
    if "rotate" in obj:
        parts.append(f"    (rotate {_fmt_num(obj['rotate'])})")
    if "linewidth" in obj:
        parts.append(f"    (linewidth {_fmt_num(obj['linewidth'])})")
    if "repeat" in obj:
        parts.append(f"    (repeat {_fmt_num(obj['repeat'])})")
    if "incrx" in obj:
        parts.append(f"    (incrx {_fmt_num(obj['incrx'])})")
    if "incry" in obj:
        parts.append(f"    (incry {_fmt_num(obj['incry'])})")
    if "comment" in obj:
        parts.append(f"    (comment \"{obj['comment']}\")")
    if "points" in obj:
        pts_str = " ".join(
            f"(xy {_fmt_num(p.get('x', 0))} {_fmt_num(p.get('y', 0))})"
            for p in obj["points"]
        )
        parts.append(f"    (pts {pts_str})")

    parts.append("  )")
    return "\n".join(parts)


def _serialize_point(tag: str, pt: dict[str, Any]) -> str:
    """Serialize a point node."""
    x = _fmt_num(pt.get("x", 0))
    y = _fmt_num(pt.get("y", 0))
    corner = pt.get("corner")
    if corner:
        return f"    ({tag} {x} {y} {corner})"
    return f"    ({tag} {x} {y})"


def _serialize_font(font: dict[str, Any]) -> str:
    """Serialize a font node."""
    parts: list[str] = ["    (font"]
    if "width" in font and "height" in font:
        parts.append(f"(size {_fmt_num(font['width'])} {_fmt_num(font['height'])})")
    if font.get("bold"):
        parts.append("bold")
    if font.get("italic"):
        parts.append("italic")
    parts.append(")")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Title block template generator
# ---------------------------------------------------------------------------

def _build_title_block_spec(
    paper_size: str,
    title: str,
    company: str,
    revision: str,
    date: str,
    sheet: str,
    custom_width: float | None,
    custom_height: float | None,
) -> dict[str, Any]:
    """Build a worksheet specification for a standard title block."""
    if custom_width and custom_height:
        w, h = custom_width, custom_height
    elif paper_size in _PAPER_SIZES:
        w, h = _PAPER_SIZES[paper_size]
    else:
        w, h = _PAPER_SIZES["A4"]

    # Margins (10 mm from each edge)
    margin = 10.0

    # Title block dimensions (bottom-right corner)
    tb_w = 150.0  # width of title block
    tb_h = 40.0   # height of title block
    tb_x = w - margin - tb_w  # left edge of title block
    tb_y = h - margin - tb_h  # top edge of title block

    objects: list[dict[str, Any]] = []

    # Outer border rectangle
    objects.append({
        "type": "rect",
        "name": "border",
        "start": {"x": margin, "y": margin},
        "end": {"x": w - margin, "y": h - margin},
        "linewidth": 0.15,
    })

    # Title block outer rectangle
    objects.append({
        "type": "rect",
        "name": "title_block",
        "start": {"x": tb_x, "y": tb_y},
        "end": {"x": w - margin, "y": h - margin},
        "linewidth": 0.15,
    })

    # Horizontal divider lines in title block (3 rows)
    row_h = tb_h / 4
    for i in range(1, 4):
        y = tb_y + row_h * i
        objects.append({
            "type": "line",
            "name": f"tb_hline_{i}",
            "start": {"x": tb_x, "y": y},
            "end": {"x": w - margin, "y": y},
        })

    # Vertical divider (split left/right halves)
    mid_x = tb_x + tb_w / 2
    objects.append({
        "type": "line",
        "name": "tb_vline",
        "start": {"x": mid_x, "y": tb_y},
        "end": {"x": mid_x, "y": h - margin},
    })

    # Text fields
    def _text(text: str, x: float, y: float, name: str, bold: bool = False) -> dict[str, Any]:
        return {
            "type": "tbtext",
            "text": text,
            "name": name,
            "pos": {"x": x, "y": y},
            "font": {"width": 1.5, "height": 1.5, "bold": bold},
        }

    # Row 1: Title (spans full width)
    objects.append(_text(title, tb_x + 5, tb_y + 3, "title"))
    # Row 2: Company | Date
    objects.append(_text(company, tb_x + 5, tb_y + row_h + 3, "company"))
    objects.append(_text(date, mid_x + 5, tb_y + row_h + 3, "date"))
    # Row 3: Revision | Sheet
    objects.append(_text(f"Rev: {revision}", tb_x + 5, tb_y + 2 * row_h + 3, "revision"))
    objects.append(_text(f"Sheet: {sheet}", mid_x + 5, tb_y + 2 * row_h + 3, "sheet"))
    # Row 4: Size label
    objects.append(_text(f"Size: {paper_size}", tb_x + 5, tb_y + 3 * row_h + 3, "size"))

    return {
        "version": 20231127,
        "generator": "kicad-eda-mcp",
        "setup": {
            "text_width": 1.5,
            "text_height": 1.5,
            "line_width": 0.15,
            "text_line_width": 0.15,
            "left_margin": margin,
            "right_margin": margin,
            "top_margin": margin,
            "bottom_margin": margin,
        },
        "objects": objects,
    }


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

@router(
    "kicad_worksheet",
    "Parse and create KiCad worksheet (.kicad_wks) page layout files. "
    "Worksheet files define custom borders and title blocks for schematics and PCBs.",
    OPERATIONS,
)
async def kicad_worksheet(
    operation: str,
    input_file: str = "",
    output_file: str = "",
    paper_size: str = "A4",
    title: str = "Title",
    company: str = "Company",
    revision: str = "1.0",
    date: str = "${DATE}",
    sheet: str = "1/1",
    custom_width: float | None = None,
    custom_height: float | None = None,
    setup: dict[str, Any] | None = None,
    objects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Worksheet router — parse and create .kicad_wks files."""

    if operation == "parse":
        if not input_file:
            return error("input_file is required")
        try:
            verr = validate_file_path(input_file, must_exist=True)
            if verr:
                return error(verr["error"])
            text = Path(input_file).read_text(encoding="utf-8")
            parsed = _parse_worksheet(text)
            return ok(parsed)
        except ValueError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to parse worksheet: {e}")

    elif operation == "info":
        if not input_file:
            return error("input_file is required")
        try:
            verr = validate_file_path(input_file, must_exist=True)
            if verr:
                return error(verr["error"])
            text = Path(input_file).read_text(encoding="utf-8")
            parsed = _parse_worksheet(text)
            # Count objects by type
            type_counts: dict[str, int] = {}
            for obj in parsed.get("objects", []):
                t = obj.get("type", "unknown")
                type_counts[t] = type_counts.get(t, 0) + 1
            return ok({
                "version": parsed.get("version"),
                "generator": parsed.get("generator"),
                "setup": parsed.get("setup", {}),
                "object_count": len(parsed.get("objects", [])),
                "object_types": type_counts,
            })
        except ValueError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to read worksheet: {e}")

    elif operation == "create":
        if not output_file:
            return error("output_file is required")
        try:
            spec: dict[str, Any] = {
                "version": 20231127,
                "generator": "kicad-eda-mcp",
                "setup": setup or {
                    "text_width": 1.5,
                    "text_height": 1.5,
                    "line_width": 0.15,
                    "text_line_width": 0.15,
                    "left_margin": 10,
                    "right_margin": 10,
                    "top_margin": 10,
                    "bottom_margin": 10,
                },
                "objects": objects or [],
            }
            text = _serialize_worksheet(spec)
            out_path = Path(output_file)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text, encoding="utf-8")
            return ok({
                "message": f"Worksheet created: {out_path}",
                "object_count": len(spec["objects"]),
            })
        except Exception as e:
            return error(f"Failed to create worksheet: {e}")

    elif operation == "create_title_block":
        if not output_file:
            return error("output_file is required")
        try:
            spec = _build_title_block_spec(
                paper_size=paper_size,
                title=title,
                company=company,
                revision=revision,
                date=date,
                sheet=sheet,
                custom_width=custom_width,
                custom_height=custom_height,
            )
            text = _serialize_worksheet(spec)
            out_path = Path(output_file)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text, encoding="utf-8")
            return ok({
                "message": f"Title block worksheet created: {out_path}",
                "paper_size": paper_size,
                "dimensions_mm": [custom_width or _PAPER_SIZES.get(paper_size, _PAPER_SIZES["A4"])[0],
                                  custom_height or _PAPER_SIZES.get(paper_size, _PAPER_SIZES["A4"])[1]],
                "object_count": len(spec["objects"]),
            })
        except Exception as e:
            return error(f"Failed to create title block: {e}")

    elif operation == "validate":
        if not input_file:
            return error("input_file is required")
        try:
            verr = validate_file_path(input_file, must_exist=True)
            if verr:
                return error(verr["error"])
            text = Path(input_file).read_text(encoding="utf-8")
            parsed = _parse_worksheet(text)
            issues: list[str] = []

            # Check for required sections.
            # 'version' is mandatory for the modern (kicad_wks) format, but the
            # legacy (page_layout) format legitimately has none — don't flag it
            # (BUG-30: previously every official page_layout worksheet was rejected).
            if parsed.get("root") == "kicad_wks" and "version" not in parsed:
                issues.append("Missing version")
            if "setup" not in parsed:
                issues.append("Missing setup section")
            setup_data = parsed.get("setup", {})
            for req in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
                if req not in setup_data:
                    issues.append(f"Setup missing: {req}")

            # Check objects have required fields
            for i, obj in enumerate(parsed.get("objects", [])):
                otype = obj.get("type", "")
                if otype in ("line", "rect") and ("start" not in obj or "end" not in obj):
                    issues.append(f"Object {i} ({otype}): missing start/end")
                if otype == "tbtext" and "text" not in obj:
                    issues.append(f"Object {i} (tbtext): missing text content")
                if otype == "polygon" and "points" not in obj:
                    issues.append(f"Object {i} (polygon): missing points")

            return ok({
                "valid": len(issues) == 0,
                "issues": issues,
                "object_count": len(parsed.get("objects", [])),
            })
        except ValueError as e:
            return error(str(e))
        except Exception as e:
            return ok({"valid": False, "issues": [f"Parse error: {e}"], "object_count": 0})

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
