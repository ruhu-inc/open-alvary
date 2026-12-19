"""Private local command service for immutable body text, with work-scoped authority."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from workbench.serialize import serialize

from .continuity import Closed, digest, encoded

BODY = "2. Substitute the following sections.\n“3. A permit lasts one year.\n5. Fees are payable in June.”\n3. This Act commences on 1 July."
RAW = serialize([{"page": 8, "units": [{"kind": "paragraph", "text": BODY}]}]).text.encode()
HASH = sha256(RAW).hexdigest()


@dataclass(frozen=True)
class Grant:
    actor: str
    work: str
    role: str
    pages: frozenset
    expires: int


def preview(raw, offset, *, language="en", layout="paragraph"):
    if language != "en" or layout != "paragraph" or raw != RAW or not raw.endswith(b"\n"):
        raise Closed("Review source layout")
    leaf = raw[:-1]
    if type(offset) is not int or not 0 < offset < len(leaf) or leaf[offset - 1 : offset] != b"\n":
        raise Closed("Invalid boundary")
    if not leaf[offset:].startswith(b"3. ") or leaf[:offset].count("“".encode()) != leaf[:offset].count(
        "”".encode()
    ):
        raise Closed("Not an outer section")
    return {
        "ranges": [[0, offset], [offset, len(leaf)]],
        "profile": [len(leaf), len(raw)],
        "labels": ["2", "3"],
        "hash": sha256(raw).hexdigest(),
        "link": {"page": 2, "section": "3", "start": offset},
        "regions": [8, 9],
    }


class Editor:
    def __init__(self, path, grant_for, clock):
        self.path = path
        self.grant_for = grant_for
        self.clock = clock
        self.rules = "pilot-1"
        self.status_available = True
        with self.transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY,actor TEXT,action TEXT,issued INTEGER,proposal TEXT,base INTEGER,environment TEXT,receipt TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS revisions(rev INTEGER PRIMARY KEY,state TEXT)")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def authorize(self, actor, action):
        grant = self.grant_for(actor)
        role = {"save": "editor", "sign": "approver", "revoke": "approver"}.get(action)
        if (
            not role
            or not grant
            or grant.actor != actor
            or grant.work != "pilot"
            or grant.role != role
            or grant.expires <= self.clock()
            or not {2, 8, 9} <= grant.pages
        ):
            raise Closed("Unavailable")

    @staticmethod
    def state(db):
        row = db.execute("SELECT state FROM revisions ORDER BY rev DESC LIMIT 1").fetchone()
        if row:
            return json.loads(row["state"])
        return {"revision": 0, "status": "public", "author": None, "snapshot": None, "signed": 0}

    def inspect(self, actor, action):
        self.authorize(actor, action)
        with self.transaction() as db:
            return self.state(db)

    def compare(self, actor, action, *, offset=None, reason="", expected):
        with self.transaction() as db:
            self.authorize(actor, action)
            state = self.state(db)
            if expected != state["revision"]:
                raise Closed("Refresh comparison")
            if action == "save":
                proposal = preview(RAW, offset) | {"rules": self.rules}
            elif action == "sign":
                if (
                    state["author"] == actor
                    or state["status"] != "waiting"
                    or state["snapshot"]["rules"] != self.rules
                ):
                    raise Closed("Independent current comparison required")
                proposal = state["snapshot"]
            else:
                if state["signed"] is None or not reason.strip():
                    raise Closed("Reason required")
                proposal = {"signed": state["signed"], "reason": reason}
            token = uuid4().hex
            db.execute(
                "INSERT INTO commands VALUES(?,?,?,?,?,?,?,NULL)",
                (token, actor, action, self.clock(), encoded(proposal), expected, digest([HASH, self.rules])),
            )
            return token, proposal

    def execute(self, actor, action, token, proposal):
        with self.transaction() as db:
            self.authorize(actor, action)
            row = db.execute(
                "SELECT * FROM commands WHERE id=? AND actor=? AND action=?", (token, actor, action)
            ).fetchone()
            if not row or not 0 <= self.clock() - row["issued"] < 86400:
                raise Closed("Unavailable")
            if encoded(proposal) != row["proposal"]:
                raise Closed("Changed command")
            state = self.state(db)
            if row["receipt"]:
                return json.loads(row["receipt"]), state if self.status_available else None
            if row["base"] != state["revision"] or row["environment"] != digest([HASH, self.rules]):
                raise Closed("Refresh comparison")
            state["revision"] += 1
            if action == "save":
                state.update(author=actor, snapshot=proposal, status="waiting")
            elif action == "sign":
                if state["author"] == actor:
                    raise Closed("Independent approval required")
                state.update(signed=state["revision"], status="signed")
            else:
                state.update(status="revoked", signed=None)
            receipt = {"action": action, "at_revision": state["revision"], "digest": digest(proposal)}
            db.execute("INSERT INTO revisions VALUES(?,?)", (state["revision"], encoded(state)))
            db.execute("UPDATE commands SET receipt=? WHERE id=?", (encoded(receipt), token))
            return receipt, state


def materialize(text, snapshot):
    """Build an isolated, publishable workbench.Text. Leave the parser result untouched."""
    from copy import deepcopy

    from workbench.structure import Node

    raw = text.serialized.text.encode()
    if snapshot != preview(raw, 101) | {"rules": "pilot-1"} or text.errors:
        raise Closed("Stale structure comparison")
    result = deepcopy(text)
    root = result.structure.root
    if len(result.serialized.leaves) != 1 or root.start != 0 or root.end != 133:
        raise Closed("Unexpected leaf geometry")
    root.children = []
    for index, (label, span) in enumerate(zip(snapshot["labels"], snapshot["ranges"], strict=True)):
        start, end = span
        root.children.append(
            Node(
                "section",
                "sec_" + label,
                label + ".",
                parent=root,
                depth=0,
                order=index,
                leaves=[0],
                trim={0: start},
                start=start,
                end=end,
                page_start=root.page_start,
                page_end=root.page_end,
            )
        )
    return result
