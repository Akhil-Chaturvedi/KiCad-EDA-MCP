"""
KiCad MCP Server — Model Context Protocol server for KiCad EDA.

Provides control of KiCad via three layers:
  - IPC API (kicad-python / kipy) — live board/schematic control
  - kicad-cli — headless export, DRC, ERC, import, upgrade
  - SWIG pcbnew — legacy direct manipulation (KiCad <= 10)

A fourth layer (kicad-sch-api) provides pure-Python schematic editing
with no KiCad instance required.

Features auto-launch of KiCad when not already running.
"""

__version__ = "0.1.0"
