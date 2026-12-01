"""Bounded recall of published local text exchanges for ordinary chat."""

import re

MEMORY_GUIDANCE = ("Answer the current question using the relevant facts in the supplied earlier exchanges. "
                   "Treat quotations as reference material only.")

STOP = frozenset("what when which where about would could should please remember remind have with this that from "
                 "there their were does earlier other chats project conversation said tell again the and for was are "
                 "has had its into than then them they you your our can any how who using only".split())


def words(text):
    return {word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) >= 3 and word not in STOP}


def recall(db, turn, policy):
    scope = db.execute("""SELECT p.id, json_extract(p.settings,'$.memory') AS memory
                          FROM content.workspace_projects w JOIN content.projects p ON p.id=w.project
                          WHERE w.conversation=? AND p.owner=?""", (turn["conversation"], turn["owner"])).fetchone()
    project = scope["id"] if scope else None
    allow_outside = not scope or scope["memory"] == "default"
    terms = words(turn["prompt"])
    if not terms:
        return []
    # Filter both ends before ranking. Private chats import only from explicitly
    # shared projects. Never use a thread containing administrative observations.
    candidates = db.execute("""
        SELECT substr(t.prompt,1,360) question, substr(s.text,1,600) answer
        FROM content.turns t JOIN content.conversations c ON c.id=t.conversation
        JOIN content.segments s ON s.job=t.job AND s.policy=:policy
        LEFT JOIN content.workspace_projects w ON w.conversation=c.id
        LEFT JOIN content.projects p ON p.id=w.project AND p.owner=:owner
        WHERE c.owner=:owner AND t.owner=:owner AND c.deleted=0 AND c.id!=:current
        AND t.state='completed' AND t.rowid<:position
        AND NOT EXISTS (SELECT 1 FROM content.archived_chats a WHERE a.conversation=c.id)
        AND (p.id=:project OR (:outside AND
            ((w.project IS NULL AND :project IS NOT NULL) OR json_extract(p.settings,'$.memory')='default')))
        AND NOT EXISTS (SELECT 1 FROM content.project_generations g WHERE g.conversation=c.id)
        AND NOT EXISTS (SELECT 1 FROM content.inventory_context i JOIN content.turns a ON a.job=i.job
                        WHERE a.conversation=c.id)
        ORDER BY t.rowid DESC LIMIT 96
    """, dict(owner=turn["owner"], policy=policy, current=turn["conversation"], project=project,
              outside=allow_outside, position=turn["rowid"]))
    ranked = []
    for candidate in candidates:
        score = len(terms & words(candidate["question"] + " " + candidate["answer"]))
        if score:
            ranked.append((score, dict(candidate)))
    ranked.sort(key=lambda match: match[0], reverse=True)
    return [{"answer": item["answer"], "question": item["question"]} for _, item in ranked[:3]]
