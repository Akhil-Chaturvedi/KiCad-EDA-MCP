"""
Routing engine package — algorithmic PCB routing via Freerouting.

Provides two routing modes:

1. **CLI Pipeline** (synchronous, DSN/SES):
   - ``ses_parser``: Parse Specctra SES files → kipy Track/Via objects
   - ``freerouting_runner``: Clone-on-demand JAR management + CLI execution
   - ``dsn_export``: DSN file staging (SWIG / sidecar / user-export)

2. **API Pipeline** (async/non-blocking, REST):
   - ``api_client``: Freerouting REST API client (sessions, jobs, DRC)
   - ``server_manager``: Start/stop Freerouting as background API server
   - ``board_json``: Serialize IPC API board → Freerouting JSON format

Architecture:

  CLI mode (synchronous):

      SWIG (read-only)          IPC API (live mutations)
      ┌──────────────┐          ┌──────────────────────┐
      │ export_dsn   │          │ import_ses           │
      │ (DSN export) │          │ (create tracks/vias) │
      └──────┬───────┘          └──────────▲───────────┘
             │                             │
             ▼                             │
      ┌──────────────┐    ┌───────────────┴────────┐
      │ Freerouting  │    │ ses_parser             │
      │ (java -jar)  │    │ (SES → kipy objects)   │
      └──────┬───────┘    └────────────────────────┘
             │
             ▼
      ┌──────────────┐
      │ SES output   │
      └──────────────┘

  API mode (async, solves 60s timeout):

      IPC API (read board)     Freerouting API Server (background)
      ┌──────────────┐          ┌──────────────────────┐
      │ get_footprints│         │ POST /sessions/create │
      │ get_pads     │─json────▶│ POST /jobs/enqueue    │
      │ get_tracks   │          │ POST /jobs/input/json │
      │ get_vias     │          │ PUT  /jobs/start       │
      └──────────────┘          │ GET  /jobs/{id} (poll) │
                                │ GET  /jobs/{id}/output │
                                └───────────┬───────────┘
                                            │
                                            ▼
                                ┌──────────────────────┐
                                │ board_json            │
                                │ (JSON → kipy items)   │
                                │ → board.create_items()│
                                └──────────────────────┘

Credits:
  - SES parser adapted from oaslananka/kicad-mcp-pro (router_core.py)
  - REST API client adapted from freerouting/freerouting-python-client (MIT)
  - Board JSON serialization adapted from freerouting/freerouting KiCad plugin (GPLv3)
  - Server management adapted from freerouting/freerouting KiCad plugin router_json_api.py
"""
