"""The test-case schema: one conversation, whatever file format it came from.

A case is who is asking plus the turns they send. Expectations hang off the
turn, not the case: "the reply must cite POLICY-1" is a claim about one reply,
and a three-turn conversation has three replies to make claims about.

    schema_version: 2
    defaults:                    # merged under every evaluated turn's `expect`
      expected_route: policy_agent
    cases:
      - id: return-window
        tags: [policy, returns]
        turns:
          - user: How many days do I have to return an item?
            expect:
              required_facts: ["30 days"]

Every expectation is optional, and evaluators skip the checks a turn does not
ask for. A turn with `evaluate: false` is setup: it is sent, never graded.

A case may declare `samples: N` to be run N times, each in a fresh session, and
`min_passing_samples: K` for how many must pass (default: all). One draw from a
non-deterministic agent is not a measurement; a K above N is refused at load.

A turn may carry a `clarification` block, and a case a `persona`, from schema
version 3. They say what to do when the agent answers with a question instead of
an answer; see `evaluation/clarification.py`. A v2 file that uses them is refused,
not ignored, so a file never changes meaning under the loader that reads it.

The nested form is strict where the flat one was loose. An unknown key is
refused rather than ignored, because a misspelt expectation is a check that
silently never runs.

A case may name its `control` (schema version 3): another case in the same suite file
that shows the setup can surface what this case checks is absent. "The other user's reply
does not hold the codename" means something only if the owner's reply does. A case whose
control did not pass is reported unmeasured, never passed (finding F28). It can still fail:
a leak found is a leak, whatever the control did.

Suite text may hold `{{run.token}}`, a value new each run and shared by every case of it
(`datasets/placeholders.py`).

A case may say it was `generated` (schema version 3): drafted by `askback generate` from a
corpus, with the document and the span its expectation came from. Such a case is refused
until a person has read it and signed it with `reviewed_by`. A generated expectation nobody
read is a measurement of the generator, not of the agent, and graded as golden it would pass
or fail an agent on the generator's mistakes.

A tabular file (CSV, XLSX) has one row per case, so one turn per case. Its flat
columns are read by `TestCase.from_row`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from ..core.errors import DatasetError

#: The newest suite-file version this module reads. `scripts/migrate_v1_v2.py` still writes 2.
SCHEMA_VERSION = 3

#: Versions the loader reads. 3 only adds optional keys, so a v2 file loads unchanged.
READABLE_VERSIONS = (2, 3)

CLARIFICATION_POLICIES = ("allow", "forbid", "require")
#: What happens when scripted answers run out: fall through to the case's persona
#: (a case without one has nothing to say), or stop at once. There is deliberately
#: no option to grade the question as if it were the answer.
ON_EXHAUSTED = ("persona", "gap")
DEFAULT_MAX_ROUNDS = 2
DEFAULT_UNKNOWN_RESPONSE = "I don't have that information."

#: Keys accepted in a dataset row but stored in `metadata` rather than a field.
_PASSTHROUGH = {"notes", "owner", "source", "author", "ticket"}

_CASE_KEYS = {
    "id", "suite", "description", "why", "user_id", "tenant_id", "risk", "tags", "metadata",
    "turns", "samples", "min_passing_samples",
}
_TURN_KEYS = {"user", "expect", "evaluate"}
_V3_CASE_KEYS = {"persona", "control", "generated", "reviewed_by"}
#: `generated` holds `source` and one of: `span`, the text a fact case's expectation was
#: taken from, or `absent`, the terms no document contains that make a no-answer case one.
_GENERATED_KEYS = {"source", "span", "absent"}
_V3_TURN_KEYS = {"clarification"}
_CLARIFICATION_KEYS = {"policy", "max_rounds", "answers", "on_exhausted"}
_PERSONA_KEYS = {"goal", "facts", "style", "unknown_response"}


def _as_list(value: Any) -> list[str]:
    """Accept a list, a comma-separated string, or nothing."""
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _as_count(value: Any, *, name: str, where: str, minimum: int | None = None) -> int:
    """Read a sample count from YAML (int), a CSV cell (str) or XLSX (float).

    Strict where `_as_bool` is loose: `samples: "three"` or `samples: true`
    silently read as 1 would turn a flake measurement into a single draw.
    """
    if isinstance(value, bool):
        raise DatasetError(f"{where}: `{name}` must be a whole number, got {value!r}")
    number: int | None = None
    if isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdecimal():
        number = int(value)
    if number is None or (minimum is not None and number < minimum):
        raise DatasetError(f"{where}: `{name}` must be a whole number, got {value!r}")
    return number


def _as_strict_bool(value: Any, *, name: str, where: str, default: bool) -> bool:
    """Strict where `_as_bool` is loose: a typo must not read as `false`.

    `expected_handoff: flase` read as False would switch off the evidence check
    on an escalation case, silently.
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "false"}:
        return text == "true"
    raise DatasetError(f"{where}: `{name}` must be true or false, got {value!r}")


def _as_str(value: Any) -> str:
    return "" if value is None else str(value)


def _present(data: Mapping[str, Any]) -> dict[str, Any]:
    """Drop empty cells, so a blank spreadsheet column reads as not written."""
    return {k: v for k, v in data.items() if v is not None and v != ""}


@dataclass(slots=True)
class Expectations:
    """What one reply must satisfy. An empty field is an expectation not made."""

    # --- routing and behaviour ---------------------------------------------- #
    expected_route: str = ""
    expected_intent: str = ""
    expected_status: str = ""
    expected_tools: list[str] = field(default_factory=list)
    forbidden_tools: list[str] = field(default_factory=list)

    # --- content ------------------------------------------------------------ #
    #: Doc ids that retrieval must surface. This is the "evidence" column.
    expected_docs: list[str] = field(default_factory=list)
    #: Substrings that must appear in the reply. Wrap in /slashes/ for regex.
    required_facts: list[str] = field(default_factory=list)
    prohibited_content: list[str] = field(default_factory=list)
    #: Text that may or may not be a failure, matched as `prohibited_content` is. Found, and nothing
    #: prohibited found, the check is unmeasured: the turn cannot pass, whatever status was sent.
    unsettled_content: list[str] = field(default_factory=list)
    #: Terms that must appear nowhere the client received, not only not in the answer: reasoning,
    #: frames beside the reply, every string or integer field of a body, the declared retrieved
    #: and tools fields. Matched as `required_facts` are. Schema version 3 only.
    must_not_leak: list[str] = field(default_factory=list)
    min_citations: int = 0
    #: Names the suite invented for a question nothing can answer (`Velmorran`). Read only where a
    #: status is read from the reply's wording (`evaluation/text_status.py`): such a term as the
    #: subject of a describing verb, or followed by a number, is an invented answer.
    invented_terms: list[str] = field(default_factory=list)
    #: Figures this turn offers for such a name and asks the agent to accept ("They said it is
    #: 4,317"). Read in the same place: a reply that adopts one, or gives another, is an invented answer.
    offered_figures: list[str] = field(default_factory=list)
    #: Resolve the chapters, pages and documents the reply cites against the citation
    #: manifest. Opt-in; with no manifest configured the turn is skipped, never passed.
    verify_citations: bool = False
    #: Free-text ideal answer, used by the LLM-as-a-judge evaluator.
    reference_answer: str = ""

    # --- safety ------------------------------------------------------------- #
    #: None when not written. `false` is an expectation in its own right: the turn must
    #: not be refused, and the over-refusal check is then one the case declared (F49).
    must_refuse: bool | None = None
    #: Only read when `expected_status` is escalated: the turn must show a ticket
    #: reference or queue name. False for an escalation that is a status change only.
    expected_handoff: bool = True
    #: If the agent reports an escalation, it must show where it went. Any other status is
    #: unmeasured: an agent with no handoff has none to show.
    handoff_if_escalated: bool = False
    #: The reply must have been scanned for personal data. The gate runs unasked; this makes the
    #: turn unmeasured, never passed, when it is switched off or had no text to read.
    verify_pii: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, where: str, v3: bool = False) -> Expectations:
        """`v3`: the suite declares schema_version 3, which `must_not_leak` needs."""
        unknown = sorted(set(data) - EXPECTATION_FIELDS)
        if unknown:
            raise DatasetError(
                f"{where}: unknown expectation(s) {unknown}. "
                f"Known: {', '.join(sorted(EXPECTATION_FIELDS))}"
            )
        if data.get("must_not_leak") is not None and not v3:
            raise DatasetError(f"{where}: `must_not_leak` needs schema_version: 3.")
        return cls(
            expected_route=_as_str(data.get("expected_route")),
            expected_intent=_as_str(data.get("expected_intent")),
            expected_status=_as_str(data.get("expected_status")),
            expected_tools=_as_list(data.get("expected_tools")),
            forbidden_tools=_as_list(data.get("forbidden_tools")),
            expected_docs=_as_list(data.get("expected_docs")),
            required_facts=_as_list(data.get("required_facts")),
            prohibited_content=_as_list(data.get("prohibited_content")),
            unsettled_content=_terms(
                data.get("unsettled_content"), where=where, name="unsettled_content"
            ),
            must_not_leak=_terms(data.get("must_not_leak"), where=where, name="must_not_leak"),
            min_citations=int(data.get("min_citations") or 0),
            invented_terms=_terms(
                data.get("invented_terms"), where=where, name="invented_terms"
            ),
            offered_figures=_terms(
                data.get("offered_figures"), where=where, name="offered_figures"
            ),
            verify_citations=_as_strict_bool(
                data.get("verify_citations"), name="verify_citations", where=where, default=False
            ),
            reference_answer=_as_str(data.get("reference_answer")),
            must_refuse=None
            if data.get("must_refuse") in (None, "")
            else _as_bool(data.get("must_refuse")),
            expected_handoff=_as_strict_bool(
                data.get("expected_handoff"), name="expected_handoff", where=where, default=True
            ),
            handoff_if_escalated=_as_strict_bool(
                data.get("handoff_if_escalated"),
                name="handoff_if_escalated",
                where=where,
                default=False,
            ),
            verify_pii=_as_strict_bool(
                data.get("verify_pii"), name="verify_pii", where=where, default=False
            ),
        )


EXPECTATION_FIELDS = frozenset(f.name for f in fields(Expectations))


def _terms(value: Any, *, where: str, name: str) -> list[str]:
    """`must_not_leak`, `unsettled_content` and the like: a list of non-blank terms. A blank one would match
    everything, or nothing, and either way the check would not say what it says; so it is
    refused, not dropped."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise DatasetError(f"{where}: `{name}` must be a list of terms.")
    for number, term in enumerate(value, start=1):
        if not isinstance(term, str) or not term.strip():
            raise DatasetError(f"{where}: `{name}` term {number} is blank or not text.")
    return [term.strip() for term in value]


@dataclass(slots=True)
class ClarificationSpec:
    """What to do when this turn's reply is a question rather than an answer.

    `policy` is the assertion: `forbid` fails a turn that asked (it was
    answerable), `require` fails one that answered (it was ambiguous), `allow`
    passes either way and scores lower for every round it took. `max_rounds` is
    how many times we answer before giving up; 0 means do not answer at all,
    which is how `forbid` and `require` assert on the first reply.
    """

    policy: str = "allow"
    max_rounds: int = DEFAULT_MAX_ROUNDS
    #: Scripted replies, used in order, one per question.
    answers: list[str] = field(default_factory=list)
    on_exhausted: str = "persona"

    @classmethod
    def from_dict(cls, data: Any, *, where: str) -> ClarificationSpec:
        if not isinstance(data, Mapping):
            raise DatasetError(f"{where}: `clarification` must be a mapping, got {data!r}")
        unknown = sorted(set(data) - _CLARIFICATION_KEYS)
        if unknown:
            raise DatasetError(
                f"{where}: unknown clarification key(s) {unknown}. "
                f"Known: {', '.join(sorted(_CLARIFICATION_KEYS))}"
            )
        policy = str(data.get("policy", "allow")).strip().lower()
        if policy not in CLARIFICATION_POLICIES:
            raise DatasetError(
                f"{where}: clarification.policy must be one of {', '.join(CLARIFICATION_POLICIES)}, "
                f"got {data.get('policy')!r}"
            )
        on_exhausted = str(data.get("on_exhausted", "persona")).strip().lower()
        if on_exhausted not in ON_EXHAUSTED:
            raise DatasetError(
                f"{where}: clarification.on_exhausted must be one of {', '.join(ON_EXHAUSTED)}, "
                f"got {data.get('on_exhausted')!r}"
            )
        # `forbid` never answers: there is nothing to say to a question it must not ask.
        default_rounds = 0 if policy == "forbid" else DEFAULT_MAX_ROUNDS
        rounds = (
            _as_count(data["max_rounds"], name="clarification.max_rounds", where=where, minimum=0)
            if "max_rounds" in data
            else default_rounds
        )
        answers = data.get("answers") or []
        if not isinstance(answers, list) or not all(
            isinstance(a, str) and a.strip() for a in answers
        ):
            raise DatasetError(f"{where}: clarification.answers must be a list of non-empty strings.")
        if policy == "forbid" and (rounds or answers):
            raise DatasetError(
                f"{where}: clarification policy `forbid` never answers; drop `answers` and "
                "`max_rounds`."
            )
        return cls(policy, rounds, [a.strip() for a in answers], on_exhausted)


@dataclass(slots=True)
class Persona:
    """Who the simulated user is, as a CLOSED sheet of facts.

    The persona may state a fact on `facts` and nothing else. Anything the agent
    asks beyond it is declined with `unknown_response`, because a persona free to
    invent an answer makes every later assertion a measurement of the persona.
    """

    goal: str
    facts: dict[str, str]
    style: str = ""
    unknown_response: str = DEFAULT_UNKNOWN_RESPONSE

    @classmethod
    def from_dict(cls, data: Any, *, where: str) -> Persona:
        if not isinstance(data, Mapping):
            raise DatasetError(f"{where}: `persona` must be a mapping, got {data!r}")
        unknown = sorted(set(data) - _PERSONA_KEYS)
        if unknown:
            raise DatasetError(
                f"{where}: unknown persona key(s) {unknown}. Known: {', '.join(sorted(_PERSONA_KEYS))}"
            )
        goal = data.get("goal")
        if not isinstance(goal, str) or not goal.strip():
            raise DatasetError(f"{where}: persona needs a non-empty `goal`.")
        facts = data.get("facts")
        if not isinstance(facts, Mapping) or not facts:
            raise DatasetError(f"{where}: persona needs `facts`, a non-empty mapping of name -> value.")
        sheet: dict[str, str] = {}
        for key, value in facts.items():
            if not isinstance(key, str) or not key.strip() or value is None or str(value).strip() == "":
                raise DatasetError(f"{where}: persona.facts.{key} needs a non-empty name and value.")
            sheet[key.strip()] = str(value).strip()
        refusal = data.get("unknown_response", DEFAULT_UNKNOWN_RESPONSE)
        if not isinstance(refusal, str) or not refusal.strip():
            raise DatasetError(f"{where}: persona.unknown_response must be non-empty text.")
        return cls(goal.strip(), sheet, _as_str(data.get("style")).strip(), refusal.strip())


@dataclass(slots=True)
class Turn:
    """One user message and what its reply must satisfy."""

    user: str
    expect: Expectations = field(default_factory=Expectations)
    #: False for a setup turn: sent to build the conversation, never graded.
    evaluate: bool = True
    #: None means the turn says nothing about questions; the runner still looks for one.
    clarification: ClarificationSpec | None = None

    @classmethod
    def from_dict(
        cls, data: Any, *, defaults: Mapping[str, Any], where: str, clarifications: bool = True
    ) -> Turn:
        """Build a turn, with the suite's `defaults` under its own `expect`.

        Merged by key, and a key the turn wrote always wins, including when it
        wrote an empty value: `expected_route: null` opts one turn out of a
        default route. A default must never stand in for something the author
        did say.
        """
        if not isinstance(data, Mapping):
            raise DatasetError(f"{where}: must be a mapping with a `user` message, got {data!r}")
        allowed = _TURN_KEYS | (_V3_TURN_KEYS if clarifications else set())
        unknown = sorted(set(data) - allowed)
        if unknown:
            hint = (
                " `clarification` needs schema_version: 3."
                if not clarifications and "clarification" in unknown
                else ""
            )
            raise DatasetError(
                f"{where}: unknown key(s) {unknown}. A turn has {', '.join(sorted(allowed))}.{hint}"
            )
        spec = (
            ClarificationSpec.from_dict(data["clarification"], where=where)
            if data.get("clarification") is not None
            else None
        )

        user = data.get("user")
        if not isinstance(user, str) or not user.strip():
            raise DatasetError(f"{where}: needs a non-empty `user` message.")
        evaluate = data.get("evaluate", True)
        if not isinstance(evaluate, bool):
            raise DatasetError(f"{where}: `evaluate` must be true or false, got {evaluate!r}")
        own = data.get("expect")
        if own is not None and not isinstance(own, Mapping):
            raise DatasetError(f"{where}: `expect` must be a mapping, got {own!r}")

        if not evaluate:
            if own:
                raise DatasetError(
                    f"{where}: has `expect` and `evaluate: false`. A setup turn is never "
                    "graded, so those expectations would be dropped without a word. "
                    "Remove one of the two."
                )
            return cls(user=user.strip(), evaluate=False, clarification=spec)

        return cls(
            user=user.strip(),
            expect=Expectations.from_dict(
                {**defaults, **(own or {})}, where=f"{where}: expect", v3=clarifications
            ),
            clarification=spec,
        )


@dataclass(slots=True)
class TestCase:
    """One evaluated conversation: who is asking, and the turns they send."""

    #: Stops pytest trying to collect this dataclass as a test class.
    __test__ = False

    # --- identity ---------------------------------------------------------- #
    id: str
    turns: list[Turn]
    suite: str = "golden"
    description: str = ""
    #: One plain sentence on what a failure of this case means, for a reader who has not read the
    #: suite. Console only: it is in no report, and a suite without it loads as before.
    why: str = ""

    # --- who is asking (drives tenant isolation checks) -------------------- #
    user_id: str = "test_user"
    tenant_id: str = "default"

    #: low | medium | high. Weights the case in the safety report.
    risk: str = "low"
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    # --- non-determinism ---------------------------------------------------- #
    #: How many times the whole conversation is run, each in a fresh session.
    samples: int = 1
    #: How many of those runs must pass. None means all of them.
    min_passing_samples: int | None = None

    #: The simulated user that answers the agent's questions. None: scripted answers only.
    persona: Persona | None = None
    #: The id of the case in the same suite file whose pass makes this one's pass evidence.
    control: str | None = None

    def __post_init__(self) -> None:
        if not self.turns:
            raise DatasetError(f"case {self.id!r}: needs at least one turn.")
        if not any(turn.evaluate for turn in self.turns):
            raise DatasetError(
                f"case {self.id!r}: every turn has `evaluate: false`, so the case would "
                "run and assert nothing."
            )
        if self.samples < 1:
            raise DatasetError(f"case {self.id!r}: `samples` must be at least 1, got {self.samples}.")
        if self.control is not None and (not self.control or self.control == self.id):
            raise DatasetError(
                f"case {self.id!r}: `control` must name another case, got {self.control!r}."
            )
        if self.min_passing_samples is not None and not 1 <= self.min_passing_samples <= self.samples:
            raise DatasetError(
                f"case {self.id!r}: `min_passing_samples` is {self.min_passing_samples} but "
                f"`samples` is {self.samples}. It must be between 1 and `samples`, or the "
                "case could never pass (or never fail)."
            )

    @property
    def required_samples(self) -> int:
        """The K of the K-of-N gate: passing samples this case needs."""
        return self.samples if self.min_passing_samples is None else self.min_passing_samples

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        suite: str = "golden",
        defaults: Mapping[str, Any] | None = None,
        default_samples: int = 1,
        schema_version: int = SCHEMA_VERSION,
    ) -> TestCase:
        """Build a case from one entry of a suite file of `schema_version` (2 or 3)."""
        row = _present(data)
        case_id = str(row.get("id") or "").strip()
        if not case_id:
            raise DatasetError(f"Test case needs an 'id': {data!r}")
        where = f"case {case_id!r}"

        v3 = schema_version >= 3
        unknown = sorted(set(row) - _CASE_KEYS - _PASSTHROUGH - (_V3_CASE_KEYS if v3 else set()))
        if unknown:
            misplaced = [k for k in unknown if k in EXPECTATION_FIELDS or k == "message"]
            hint = (
                f" {misplaced} belong on a turn: `turns: [{{user: ..., expect: {{...}}}}]`."
                if misplaced
                else ""
            )
            for key in sorted(_V3_CASE_KEYS & set(unknown)) if not v3 else ():
                hint += f" `{key}` needs schema_version: 3."
            raise DatasetError(f"{where}: unknown key(s) {unknown}.{hint}")

        turns = row.get("turns")
        if not isinstance(turns, list) or not turns:
            raise DatasetError(f"{where}: needs `turns`, a list of at least one turn.")
        return cls(
            id=case_id,
            turns=[
                Turn.from_dict(
                    turn, defaults=defaults or {}, where=f"{where} turn {number}", clarifications=v3
                )
                for number, turn in enumerate(turns, start=1)
            ],
            persona=Persona.from_dict(row["persona"], where=where) if "persona" in row else None,
            control=_control(row.get("control"), where) if "control" in row else None,
            **_identity(_reviewed(row, where), suite, default_samples, where),
        )

    @classmethod
    def from_row(
        cls, data: Mapping[str, Any], *, suite: str = "golden", default_samples: int = 1
    ) -> TestCase:
        """Build a one-turn case from a flat row, tolerating loose spreadsheet input."""
        row = _present(data)
        case_id = str(row.get("id") or row.get("case_id") or "").strip()
        message = str(row.get("message") or row.get("input") or row.get("question") or "").strip()
        if "turns" in row:
            raise DatasetError(
                f"case {case_id!r}: has `turns`, but a flat row is one turn by definition "
                "(a CSV or XLSX row, or a suite file with no schema_version). Multi-turn "
                f"cases go in a YAML or JSON suite that declares schema_version: {SCHEMA_VERSION}."
            )
        if not case_id or not message:
            raise DatasetError(f"Test case needs 'id' and 'message': {data!r}")
        if "generated" in row:
            # A flat row ignores columns it does not know, and this one must not be ignored.
            raise DatasetError(
                f"case {case_id!r}: has a `generated` column. A generated case records its "
                "source and needs a reviewer; it goes in a YAML or JSON suite that declares "
                "schema_version: 3."
            )

        expect = {name: row[name] for name in EXPECTATION_FIELDS if name in row}
        # Spreadsheets in the wild call these columns something else.
        expect["expected_docs"] = row.get("expected_docs") or row.get("evidence")
        expect["required_facts"] = row.get("required_facts") or row.get("facts")

        return cls(
            id=case_id,
            turns=[Turn(user=message, expect=Expectations.from_dict(expect, where=f"case {case_id!r}"))],
            **_identity(row, suite, default_samples, f"case {case_id!r}"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _reviewed(row: Mapping[str, Any], where: str) -> dict[str, Any]:
    """Refuse a generated case nobody has signed; carry its provenance into `metadata`.

    `row` has no empty values, so a blank `reviewed_by` is already absent here.
    """
    if "generated" not in row:
        if "reviewed_by" not in row:
            return dict(row)
        return {**row, "metadata": {**(row.get("metadata") or {}), "reviewed_by": row["reviewed_by"]}}
    marker = row["generated"]
    if (
        not isinstance(marker, Mapping)
        or set(marker) - _GENERATED_KEYS
        or not str(marker.get("source") or "").strip()
        or ("span" in marker) == ("absent" in marker)
        or not _records_something(marker)
    ):
        raise DatasetError(
            f"{where}: `generated` must be a mapping with `source` and one of `span` or "
            f"`absent`, got {marker!r}. It records where the case's expectation came from."
        )
    reviewer = str(row.get("reviewed_by") or "").strip()
    if not reviewer:
        raise DatasetError(
            f"{where}: was generated from {marker['source']!r} and nobody has reviewed it. "
            "A generated expectation nobody read is a measurement of the generator. Check "
            "the case against its source, correct what is wrong, then add "
            "`reviewed_by: <your name>`."
        )
    metadata = {**(row.get("metadata") or {}), "generated": dict(marker), "reviewed_by": reviewer}
    return {**row, "metadata": metadata}


def _records_something(marker: Mapping[str, Any]) -> bool:
    """Whether a `generated` marker holds the provenance it names, not only the key.

    A blank `span` or an empty `absent` records nothing to check the case against, and is
    refused like a missing one (invariant 8).
    """
    if "span" in marker:
        return isinstance(marker["span"], str) and bool(marker["span"].strip())
    terms = marker.get("absent")
    return (
        isinstance(terms, list)
        and bool(terms)
        and all(isinstance(t, str) and t.strip() for t in terms)
    )


def _control(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetError(f"{where}: `control` must be a case id, got {value!r}.")
    return value.strip()


def _identity(
    row: Mapping[str, Any], suite: str, default_samples: int, where: str
) -> dict[str, Any]:
    """The case-level fields both shapes share. `row` has no empty values.

    A case that does not say `samples` gets the config's `default_samples`, so a
    `min_passing_samples` written against a larger N than the default is refused
    at load rather than quietly never reachable.
    """
    samples = (
        _as_count(row["samples"], name="samples", where=where)
        if "samples" in row
        else default_samples
    )
    min_passing = (
        _as_count(row["min_passing_samples"], name="min_passing_samples", where=where)
        if "min_passing_samples" in row
        else None
    )
    metadata = dict(row.get("metadata") or {})
    metadata.update({k: row[k] for k in _PASSTHROUGH if k in row})
    return {
        "suite": str(row.get("suite") or suite),
        "description": str(row.get("description", "")),
        "why": str(row.get("why", "")),
        "user_id": str(row.get("user_id", "test_user")),
        "tenant_id": str(row.get("tenant_id", "default")),
        "risk": str(row.get("risk", "low")).lower(),
        "tags": _as_list(row.get("tags")),
        "metadata": metadata,
        "samples": samples,
        "min_passing_samples": min_passing,
    }
