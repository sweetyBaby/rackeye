
# BMS Report Toolkit - English Edition

This package is an English-only build of your original scripts. All user-visible
text (CLI help, report titles, table headers) has been translated, and common
Chinese console messages were replaced with English.

## Entry points

- `python -m main run-merged --root ./data --out final_report.html`
  -> Build a single combined HTML with Cells + Aux + Temps (+ Faults if present).

- `python -m main run-cells-aux --root ./data`
  -> Cells + Aux report (single HTML).

- `python -m main run-temps --root ./data`
  -> Temperature report (single HTML).

- `python -m main run-faults --root ./data/FaultLogs`
  -> Fault report (single HTML).

## Notes

- Legacy renderers (`legacy_temps.py` and `legacy_cells_aux.py`) are very large;
  targeted replacements were performed to keep behavior stable while switching
  their labels to English. If you discover any remaining Chinese labels inside
  the HTML, they can be added to the replacement dictionary later.

## Runner outputs

- The one-click runner (`run_bms_report.py`) produces `<start-time>_test.html`. When `data/FaultLogs/` is present, the merged HTML automatically includes the fault analysis section (no separate file).
