"""Post-projection counts. Teacher-review paths and grades have separate ledgers."""

from collections import Counter, defaultdict
from path_graph import inside, _cluster_links
from response_labels import match
from response_roles import Document, digest


def historical(rows, sources, answers, audits, projections):
    """Measure v14, v15 alone and union as positions, never accepted answers."""
    counts = defaultdict(Counter)
    targets = []
    traces = []
    for row, old, audit, now in zip(rows, answers, audits, projections, strict=True):
        i = row["index"]
        record = sources[digest(row["question"])]
        joined = now["alignment"]
        claim = now["projection"]
        if (
            i != old["index"]
            or i != audit["index"]
            or i != now["index"]
            or old["question_sha256"] != claim["question_sha256"]
            or old["answer_sha256"] != claim["answer_sha256"]
            or old["source_sha256"] != joined["source_sha256"]
            or any(r["action"] != "teacher_review" for r in (old, joined, claim))
        ):
            raise ValueError("Misaligned historical projection")
        current = {entry["side"]: entry for entry in joined["positions"]}
        for d in audit["decisions"]:
            j = d["position"]
            target = record["targets"][j] if j is not None else {}
            path = bool(target.get("path") and target["path"]["path"])
            role = old["slots"][j]["answer_role"] if j is not None else None
            link = current.get(j)
            old_hit = path and bool(role)
            fresh = bool(link and link["source_anchor"])
            compare = link["comparison"] if link else "insufficient"
            if fresh and not path:
                raise ValueError("Unsupported source path")
            if "residual" in d["masks"] and path and not role:
                targets.append((i, j))
            same = (
                old_hit
                and fresh
                and tuple(role["anchor"]) == tuple(claim["links"][j]["number"])
            )
            for group in (
                "all",
                "expected",
                "zero",
                "residual",
                "all_swapped",
                "candidates",
            ):
                if group not in d["masks"]:
                    continue
                counts[group].update(
                    points=1,
                    previous=int(old_hit),
                    new_only=int(fresh and not old_hit),
                    prior_only=int(old_hit and not fresh),
                    both=int(old_hit and fresh),
                    same_number_span=int(same),
                    proposed=int(fresh),
                    union=int(old_hit or fresh),
                    equal=int(compare == "equal"),
                    different=int(compare == "different"),
                    fragment_equal=int(bool(link and link["fragment"] == "equal")),
                    fragment_different=int(
                        bool(link and link["fragment"] == "different")
                    ),
                )
            traces.append(
                dict(
                    index=i,
                    slot=d["slot"],
                    position=j,
                    prior_position=old_hit,
                    new_position=fresh,
                    same_number_span=same,
                    comparison=compare,
                    action="teacher_review",
                )
            )
    return counts, targets, traces


def _distinct(frame, g):
    return any(
        a != b
        and inside(g["owner"], a["span"])
        and inside(g["number"], b["span"])
        and (a["span"][1] <= b["span"][0] or b["span"][1] <= a["span"][0])
        for a in frame["args"]
        for b in frame["args"]
    )


def labelled(rows, targets, projections, gold, hold, observations, syntax):
    """Independent gold becomes available here. Models are auxiliary probes only."""
    counts = defaultdict(Counter)
    traces = []
    if len(set(targets)) != len(targets):
        raise ValueError("Repeated target")
    for i, j in targets:
        q, a = rows[i]["question"], rows[i]["answer"]
        g = gold[q, a][j]
        result = projections[i]["projection"]
        if result["answer_sha256"] != digest(a) or result["question_sha256"] != digest(
            q
        ):
            raise ValueError("Different labelled answer")
        link = result["links"][j] if result["links"] else None
        initial = match(g, result["locations"][j] if result["locations"] else None)
        state = match(g, link)
        preferred = link and link["shared_from"] is not None
        captures = observations[digest(a)]
        proposed = any(_distinct(frame, g) for frame in captures["frames"])
        groups = captures["clusters"]
        coref = any(inside(g["owner"], span) for cluster in groups for span in cluster)
        pairs = _cluster_links(Document(a, syntax[a], {}), groups)
        alternate = any(
            inside(g["owner"], left) or inside(g["owner"], right)
            for left, right in pairs
        )
        part = "held" if digest(q) in hold else "development"
        for key in ("all", part, g["link"] or "disputed"):
            counts[key].update(
                points=1,
                initial_located=int(initial == "located"),
                initial_mismatch=int(initial == "mismatch"),
                srl_separate_arguments=int(proposed),
                coref_mention=int(coref),
                coref_cross_sentence=int(alternate),
                shared_location=int(state == "located" and bool(preferred)),
                located_with_srl=int(state == "located" and proposed),
                predicate_agreed=int(g["predicate"] is not None),
                predicate_exact=int(
                    bool(
                        link
                        and g["predicate"]
                        and tuple(g["predicate"]) == tuple(link["predicate"])
                    )
                ),
                **{state: 1},
            )
        traces.append(
            dict(
                index=i,
                side=j,
                part=part,
                annotation=g,
                position=state,
                initial=initial,
                srl_separate_arguments=proposed,
                cluster_mention=coref,
                coref_cross_sentence=alternate,
                action="teacher_review",
            )
        )
    return counts, traces
