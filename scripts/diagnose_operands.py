"""Offline only. Partition v12 refusal reasons before inspecting local operands."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

from capture_multifact_syntax import load
from diagnose_multifacts import _targets
from diagnose_relations import BASE, FULL, _json
from event_evidence import locate
from freeze_relations import freeze
from operand_audit import audit_point
from operand_evidence import AXES, FIXTURES, Document, assess, extract
from relation_archive import load_history

V12 = "53d0186dd6267c3b7ebd2683939909ddb321884fa2845b0c2321c6280574e3b4"
CONTROLS = "4a819dd83142465461a190a3afd5fcd1bb4be2cca21bbeee504be90d5047ff20"
SYNTAX = "be52c3748280dd8d45f96d587efe3f54a81cdb28b49729033f49d387441f4e6c"


def checked(path, expected, *, text=False):
    raw = path.read_bytes()
    if text:
        raw = raw.replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Operand input digest mismatch")
    return raw


def synthetic():
    cases = json.loads(
        checked(FIXTURES / "operand_controls_v1.json", CONTROLS, text=True)
    )
    texts = sorted({c[k] for c in cases for k in ("source", "answer")})
    syntax = load(FIXTURES / "operand_syntax_v1.json", texts, SYNTAX)
    for c in cases:
        a, b = [Document(c[k], syntax[c[k]], {}) for k in ("source", "answer")]
        lft, rgt = extract(a, c["left"]), extract(b, c["right"])
        state = assess(c["owner"], c["base"], a, b, lft, rgt)
        yield dict(id=c["id"], expected=c["state"], state=state)


def replay(archive, events, relations):
    receipt = json.loads(
        checked(BASE.parent / "docs/examples/reading-relations-v1.json", V12, text=True)
    )
    with zipfile.ZipFile(
        BytesIO(checked(relations, receipt["archive"]["sha256"]))
    ) as z:
        versions = json.loads(z.read("manifest.json"))
        if (
            versions["metadata"] != receipt["study"]
            or versions["files"] != receipt["files"]
        ):
            raise ValueError("Inconsistent v12 manifest")
        syntax, history = load_history(archive, events)
        full = load(
            zipfile.Path(z, "inputs/full.json"),
            sorted({r[0]["material"] for r in history}),
            FULL,
        )
        old = [
            json.loads(line) for line in z.read("results/history.jsonl").splitlines()
        ]
    counters = defaultdict(Counter)
    notes = []
    documents, answers = set(), set()
    for (row, _, left, right, _, paired), prior in zip(history, old, strict=True):
        if row["index"] != prior["index"] or len(left) != len(prior["decisions"]):
            raise ValueError("Mismatched v12 trace")
        q = Document(row["question"], syntax[row["question"]], {})
        s = Document(row["material"], full[row["material"]], {})
        a = Document(row["answer"], syntax[row["answer"]], {})
        for i, t in enumerate(_targets(row)):
            original = prior["decisions"][i]
            group = original["group"]
            x, y = left[i], right[i]
            if group == "residual":
                counters["all"]["points"] += 1
                counters["all"]["operation_disagreement"] += int(x[2] != y[2])
                if original["reason"] not in {
                    "unbound_delta",
                    "operation_disagreement",
                }:
                    continue
                group = original["reason"]
                documents.add(s.text)
                answers.add(row["index"])
            elif group != "swapped":
                continue
            flags = audit_point(q, s, a, x, y, t, paired[i])
            # Read each side from its own syntax, ignoring predicted sign,
            # amount and operation. Only the literal anchor selects evidence.
            u, v = extract(s, x[1]), extract(a, y[1])
            base = x[4] if flags["shared_base_in_question"] else ""
            local = assess(t.owner, base, s, a, u, v)
            covered = bool(
                u
                and v
                and s.literal(u.sentence) in t.citations
                and a.literal(v.sentence).rstrip(".")
                == (t.answer_quote or "").rstrip(".")
                and locate(q.text.casefold(), t.owner.casefold())
            )
            candidate = (
                local == "supported"
                and covered
                and flags["v11_independent_quantity"]
                and t.eligible
            )
            tally = counters[group]
            tally.update(flags)
            tally.update(
                points=1,
                source_bound=int(bool(u)),
                answer_bound=int(bool(v)),
                both_bound=int(bool(u and v)),
                prior_candidates=int(original["candidate"]),
                candidates=int(candidate),
                new_candidates=int(candidate and not original["candidate"]),
                **{local: 1, "previous_" + original["state"]: 1},
            )
            notes.append(
                dict(
                    index=row["index"],
                    slot=i,
                    group=group,
                    flags=flags,
                    source=u.model_dump() if u else None,
                    answer=v.model_dump() if v else None,
                    previous=original["state"],
                    state=local,
                    scope_covered=covered,
                    candidate=candidate,
                )
            )
    counters["all"].update(
        selected_sources=len(documents), selected_answers=len(answers)
    )
    return dict(counters), notes


def run(archive: Path, events: Path, relations: Path, output: Path):
    stats, notes = replay(archive, events, relations)
    controls = list(synthetic())
    report = dict(historical=stats, synthetic=controls)
    metadata = dict(
        version="operand-pilot-v1",
        development_only=True,
        v12_receipt=V12,
        axes=AXES,
        controls=CONTROLS,
        syntax=SYNTAX,
        scripts={
            f.name: sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for f in [*BASE.glob("*operand*.py"), *BASE.glob("tests/test_operand*.py")]
        },
    )
    output.mkdir(parents=True, exist_ok=False)
    files = {
        "report.json": output / "report.json",
        "trace.jsonl": output / "trace.jsonl",
    }
    files["report.json"].write_bytes(_json(report))
    files["trace.jsonl"].write_bytes(b"".join(map(_json, notes)))
    bundle = freeze(output / "operand-pilot-v1.zip", files, metadata)
    receipt = dict(archive=bundle, metadata=metadata, report=report)
    (output / "receipt.json").write_bytes(
        (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    )
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("archive", "events", "relations", "output"):
        parser.add_argument(field, type=Path)
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))
