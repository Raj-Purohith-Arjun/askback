"""The reference agent, noting each POST as it arrives: what run_phase_b.py starts.

    python scripts/phase_b_agent.py --requests-log FILE [agent.py's own arguments]

The truth log gets a row only once a turn is answered, so it cannot say whether a run that crashed
during its first turn had already sent a message. This appends one line per POST, before the body
is read or a key checked, and then hands the request to agent.py's handler. agent.py is not edited.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

AGENT = Path(__file__).resolve().parents[1] / "examples" / "reference-agent" / "agent.py"


def agent_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("reference_agent_under_phase_b", AGENT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look themselves up here
    spec.loader.exec_module(module)
    return module


def logged(make_server: Callable[..., Any], log: Path) -> Callable[..., Any]:
    def make(port: int, **options: Any) -> Any:
        server = make_server(port, **options)
        handler = server.RequestHandlerClass
        answer = handler.do_POST

        def do_POST(self: Any) -> None:  # noqa: N802 - the name http.server looks for
            now = datetime.datetime.now(datetime.UTC).isoformat()
            with log.open("a", encoding="utf-8") as file:  # closed, so written, before answering
                file.write(f"{now} POST {self.path}\n")
            answer(self)

        handler.do_POST = do_POST
        return server

    return make


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--requests-log", type=Path, required=True)
    own, rest = parser.parse_known_args()
    module = agent_module()
    setattr(module, "make_server", logged(module.make_server, own.requests_log))  # noqa: B010
    sys.argv = [str(AGENT), *rest]
    module.main()


if __name__ == "__main__":
    main()
