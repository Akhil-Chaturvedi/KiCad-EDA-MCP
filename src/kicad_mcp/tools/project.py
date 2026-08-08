"""kicad_project router — KiCad project management."""

from __future__ import annotations

from typing import Any

from ..framework import check_mutation_allowed, error, ok, router

OPERATIONS = {
    "get_info": "Get project name, path, and text variables. No params.",
    "get_text_variables": "Get project text variables. No params.",
    "set_text_variables": "Set project text variables. Params: variables (dict). Requires mutations.",
    "expand_text_variables": "Expand text variables in a string. Params: text.",
    "get_net_classes": "Get project net classes. No params.",
}


@router("kicad_project", "KiCad project management: text variables, net classes.", OPERATIONS)
async def kicad_project(
    operation: str,
    text: str | None = None,
    variables: dict | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    from ..backends.ipc_backend import get_project

    project = get_project()
    if project is None:
        return error("No project available. Ensure KiCad is running with a project open.")

    if operation == "get_info":
        return ok({"name": project.name, "path": getattr(project, "path", "")})
    elif operation == "get_text_variables":
        try:
            tv = project.get_text_variables()
            return ok({"variables": str(tv)})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))
    elif operation == "set_text_variables":
        if not variables:
            return error("set_text_variables requires variables (dict)")
        blocked = check_mutation_allowed("set_text_variables", dry_run=dry_run)
        if blocked:
            return blocked
        if dry_run:
            return ok({"dry_run": True, "variables": variables}, message="Would set text variables")
        try:
            project.set_text_variables(variables)
            return ok({"variables": variables}, message="Text variables set")
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))
    elif operation == "expand_text_variables":
        if not text:
            return error("expand_text_variables requires text")
        return ok({"expanded": project.expand_text_variables(text)})
    elif operation == "get_net_classes":
        try:
            classes = project.get_net_classes()
            return ok({"net_classes": [str(c) for c in classes]})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    return error(f"Unknown operation: {operation!r}")
