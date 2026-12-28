"""Fixed-subject ablations and a separate, rubric-free question experiment."""

from collections import Counter, defaultdict
from dataclasses import asdict

from path_audit import evaluate
from path_frames import dependency, propbank
from path_graph import inside
from path_facts import facts
from relation_paths import Document
from triad_question import focus
from triad_routes import complete_roles, extend


def captures(materials, syntax, requests, outputs, clusters, links):
    indexed = defaultdict(list)
    for r, raw in zip(requests, outputs, strict=True):
        indexed[r["id"]].append((r, raw))
    contexts = {}
    for k, text in sorted(materials.items()):
        doc = Document(text, syntax[text], {})
        model, _ = propbank(doc, *zip(*indexed[k], strict=True))
        contexts[text] = model, clusters[text], links[k]
    return contexts


def _ablate(doc, question, subjects, frames, clusters, lexicon, links, predicted):
    counts = Counter()
    swapped = extend(question, doc, subjects[::-1], frames, clusters, lexicon, links)
    for i, row in enumerate(predicted):
        path = row["path"]
        counts.update(slots=1, stable=int(path == swapped[1 - i]["path"]))
        if not path:
            continue
        for step in path["steps"]:
            reduced = [f for f in frames if f.line != step["line"]]
            new = extend(question, doc, subjects, reduced, clusters, lexicon, links)[i][
                "path"
            ]
            counts.update(cuts=1, abstained=int(not new))
            if new:
                counts[
                    "same_anchor"
                    if new["observation"]["anchor"] == path["observation"]["anchor"]
                    else "other_anchor"
                ] += 1
    return counts


def _overlap(gold, docs, contexts):
    # Direct overlap is a descriptive probe, never a relation label or decision.
    overlap = Counter()
    for (key, _), path in gold.items():
        links = contexts[docs[key]["text"]][2]
        for a, b in zip(path["steps"], path["steps"][1:]):
            left, right = a["target"], b["source"]
            shared = any(
                (inside(u, left) or inside(left, u))
                and (inside(v, right) or inside(right, v))
                for e in links
                for u, v in ((e.head, e.tail), (e.tail, e.head))
            )
            overlap.update(joins=1, any_label_either_direction=int(shared))
    return overlap


def study(docs, syntax, owners, contexts, lexicon, gold):
    records = defaultdict(dict)
    frames = defaultdict(dict)
    probes = Counter()
    role_rows = []
    for k, d in sorted(docs.items()):
        text, q = d["text"], d["question"]
        doc = Document(text, syntax[text], {})
        query = Document(q, syntax[q], {})
        pair = focus(query)
        model, clusters, links = contexts[text]
        base = list(dependency(doc)) + model
        new = list(complete_roles(doc)) + model
        role_rows.append(dict(id=k, frames=list(map(asdict, new))))
        for mode, ff, lex, rels in (
            ("v13", base, {}, ()),
            ("bridges", base, lexicon, links),
            ("roles", new, {}, ()),
            ("parallel", new, {}, ()),
            ("wordnet", new, lexicon, ()),
            ("combined", new, lexicon, links),
            ("question_only", new, lexicon, links),
        ):
            frames[mode][k] = ff
            if mode == "question_only" and not pair:
                for i in (0, 1):
                    records[mode][k, i] = dict(
                        retrieval="no_query_pair",
                        path=None,
                        question_mention=None,
                        slot=i,
                        action="teacher_review",
                    )
                continue
            subjects = (
                tuple(query.literal(span) for span in pair)
                if mode == "question_only"
                else owners[k]
            )
            if mode in {"v13", "roles"}:
                found = facts(q, doc, subjects, ff, clusters)
            else:
                found = extend(q, doc, subjects, ff, clusters, lex, rels)
            if mode == "combined":
                probes.update(_ablate(doc, q, subjects, ff, clusters, lex, rels, found))
            for i, row in enumerate(found):
                records[mode][k, i] = row

    report = {}
    trace = []
    accepted = {}
    for mode, observed in records.items():
        result, outcomes = evaluate(observed, frames[mode], gold)
        accepted[mode] = {k for k, r in outcomes.items() if r.get("complete")}
        stages = Counter()
        for r in outcomes.values():
            if r.get("complete"):
                stage = "complete"
            elif not all(r["coverage"]):
                stage = "local_role"
            elif r.get("primary"):
                stage = "support"
            else:
                stage = "unresolved_path"
            stages[stage] += 1
            r["stage"] = stage
        result["stages"] = stages
        result.update(
            gained_vs_v13=len(accepted[mode] - accepted["v13"]),
            lost_vs_v13=len(accepted["v13"] - accepted[mode]),
        )
        report[mode] = result
        for (k, i), r in sorted(observed.items()):
            trace.append(dict(mode=mode, id=k, slot=i, record=r, audit=outcomes[k, i]))
    gliner = Counter(e.label for _, _, links in contexts.values() for e in links)
    return (
        dict(
            experiments=report,
            perturbations=probes,
            extracted_links=gliner,
            overlap=_overlap(gold, docs, contexts),
        ),
        trace,
        role_rows,
    )
