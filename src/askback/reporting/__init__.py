"""Report writers: JSON, HTML, Excel, a Markdown summary, JUnit XML and SARIF.

Every writer redacts before it writes (see `redaction`), and defaults to `ci`.
The JSON is the canonical report; the others are views of it.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ..core.logging import get_logger
from ..evaluation.gates import GateVerdict
from ..evaluation.results import RunReport
from .html_report import render_html, write_html
from .json_report import write_json
from .junit_report import render_junit, write_junit
from .markdown_report import render_markdown, write_markdown
from .redaction import DEFAULT_MODE, MODES, redact_report, redacted, resolve_mode
from .sarif_report import Location, Locations, locate_cases, render_sarif, write_sarif

log = get_logger(__name__)

FORMATS = ("json", "html", "xlsx", "md", "junit", "sarif")


def write_reports(
    report: RunReport,
    directory: str | Path,
    *,
    formats: Sequence[str] = ("json", "html"),
    stem: str | None = None,
    redaction: str = DEFAULT_MODE,
    gates: Sequence[GateVerdict] | None = None,
    locations: Locations | None = None,
) -> dict[str, Path]:
    """Write the requested formats, redacted to `redaction`, and return {format: path}.

    `gates` is `askback.gate(...).verdicts`; `junit` and `sarif` read it, and without it
    those files say they have no verdict. `html` and `md` read it for what to say beside a
    pass rate that rests on guessed config values, and `xlsx` for how it labels them. `md`
    also reads it for its Gates section, which without it says no verdict was given. `locations` is `locate_cases(dataset)`, which
    `sarif` needs to point at a case's suite file.

    A format that is unavailable (openpyxl missing, say) is logged and skipped
    rather than failing the run: the JSON report is the one that must survive.
    """
    base = Path(directory)
    name = stem or report.run_id
    written: dict[str, Path] = {}
    # Once, and outside the per-format guard below: a report that cannot be
    # redacted is not written at all, in any format.
    view = redacted(report, redaction)

    for fmt in formats:
        try:
            if fmt == "json":
                written["json"] = write_json(view, base / f"{name}.json", redaction=redaction)
            elif fmt == "html":
                written["html"] = write_html(
                    view, base / f"{name}.html", redaction=redaction, gates=gates
                )
            elif fmt == "md":
                written["md"] = write_markdown(
                    view, base / f"{name}.md", redaction=redaction, gates=gates
                )
            elif fmt == "junit":
                # `.junit.xml`, so a CI glob for test results cannot pick up other XML.
                written["junit"] = write_junit(
                    view, base / f"{name}.junit.xml", gates=gates, redaction=redaction
                )
            elif fmt == "sarif":
                written["sarif"] = write_sarif(
                    view,
                    base / f"{name}.sarif",
                    gates=gates,
                    locations=locations,
                    redaction=redaction,
                )
            elif fmt == "xlsx":
                from .excel_report import write_excel

                written["xlsx"] = write_excel(
                    view, base / f"{name}.xlsx", redaction=redaction, gates=gates
                )
            else:
                log.warning("Unknown report format %r; expected one of %s", fmt, FORMATS)
        except Exception as exc:  # noqa: BLE001 - one bad writer must not lose the run
            log.error("Could not write %s report: %s", fmt, exc)

    return written


__all__ = [
    "DEFAULT_MODE",
    "FORMATS",
    "Location",
    "Locations",
    "MODES",
    "locate_cases",
    "redact_report",
    "redacted",
    "render_html",
    "render_junit",
    "render_markdown",
    "render_sarif",
    "resolve_mode",
    "write_html",
    "write_json",
    "write_junit",
    "write_markdown",
    "write_reports",
    "write_sarif",
]
