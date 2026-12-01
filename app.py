"""Route synthetic annotation tasks through assignment, submission and two-person review."""
from collections import defaultdict
from contextlib import closing
from enum import Enum
import json
from typing import Annotated
import os
import sqlite3
from fastapi import Depends, FastAPI, Header, HTTPException, Path as ApiPath, Response
from pydantic import BaseModel, Field
from delivery import build_manifest, canonical, compare_manifests, fingerprint, verify_manifest

app = FastAPI()

class Actor(str, Enum):
    dispatch = "dispatch"
    annotator_a = "annotator_a"
    annotator_b = "annotator_b"
    reviewer = "reviewer"

class CreateTask(BaseModel):
    sample: str = Field(min_length=1, max_length=80)
    annotator: Actor

class Revision(BaseModel):
    version: int = Field(ge=1)

class Decision(Revision):
    accepted: bool

def db():
    conn=sqlite3.connect(os.getenv("REVIEW_DB","review.sqlite"),isolation_level=None)
    conn.row_factory=sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS task (id INTEGER PRIMARY KEY, sample TEXT NOT NULL,
            annotator TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS task_event (task_id INTEGER NOT NULL, version INTEGER NOT NULL,
            actor TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(task_id,version));
        CREATE TABLE IF NOT EXISTS delivery (name TEXT PRIMARY KEY, manifest TEXT NOT NULL,
            sha256 TEXT NOT NULL);

    """)
    return conn

def actor_from_demo_token(token):
    # Simulated local identities. The header is supplied by the FastAPI dependency below.
    try: return Actor(token)
    except ValueError as error: raise HTTPException(403,"Unknown demo actor") from error

def actor_by_header(x_demo_actor: str=Header()):
    return actor_from_demo_token(x_demo_actor)

@app.post("/tasks",status_code=201)
def create(task:CreateTask, actor:Actor=Depends(actor_by_header)):
    if actor!=Actor.dispatch or task.annotator not in {Actor.annotator_a,Actor.annotator_b}:
        raise HTTPException(403)
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        key=conn.execute("INSERT INTO task(sample,annotator,state,version) VALUES(?,?,'assigned',1)",
            (task.sample,task.annotator.value)).lastrowid
        conn.execute("INSERT INTO task_event VALUES(?,1,?,'assigned')",(key,actor.value))
    return {"id":key,"version":1,"state":"assigned"}

def transition(key, actor, revision, allowed, next_state, owner_required):
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("SELECT * FROM task WHERE id=?",(key,)).fetchone()
        if not row:
            raise HTTPException(404)
        required=row["annotator"] if owner_required else "reviewer"
        if actor.value!=required:
            raise HTTPException(403)
        if row["version"]!=revision or row["state"] not in allowed:
            raise HTTPException(409,"Stale version or wrong state")
        new_version=revision+1
        conn.execute("UPDATE task SET state=?,version=? WHERE id=?",(next_state,new_version,key))
        conn.execute("INSERT INTO task_event VALUES(?,?,?,?)",(key,new_version,actor.value,next_state))
    return {"id":key,"version":new_version,"state":next_state}

@app.post("/tasks/{key}/submit")
def submit(key:int, input:Revision, actor:Actor=Depends(actor_by_header)):
    return transition(key,actor,input.version,{"assigned","rework"},"submitted",True)

@app.post("/tasks/{key}/review")
def review(key:int, input:Decision, actor:Actor=Depends(actor_by_header)):
    return transition(key,actor,input.version,{"submitted"},"accepted" if input.accepted else "rework",False)

@app.get("/tasks/{key}/events")
def timeline(key:int, actor:Actor=Depends(actor_by_header)):
    if actor not in {Actor.reviewer,Actor.dispatch}: raise HTTPException(403)
    with closing(db()) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT version,actor,state FROM task_event WHERE task_id=? ORDER BY version",(key,))]


ReleaseName = Annotated[str, ApiPath(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")]
TaskId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class DeliveryRequest(BaseModel):
    task_ids: list[TaskId] = Field(min_length=1, max_length=200)
    seed: str = Field(default="review-v1", min_length=1, max_length=48)
    per_annotator: int = Field(default=1, strict=True, ge=1, le=25)


def delivery_by_name(conn, release):
    row = conn.execute("SELECT manifest,sha256 FROM delivery WHERE name=?", (release,)).fetchone()
    if not row:
        return None
    try:
        envelope = {"manifest": json.loads(row["manifest"]), "sha256": row["sha256"]}
        if verify_manifest(envelope) and envelope["manifest"]["release"] == release:
            return envelope
    except (AttributeError, ValueError, KeyError, TypeError):
        pass
    raise HTTPException(500, "Stored delivery failed integrity verification")


def require_delivery(conn, release):
    envelope = delivery_by_name(conn, release)
    if envelope is None:
        raise HTTPException(404, "Delivery not found")
    return envelope


@app.put("/deliveries/{release}", status_code=201)
def freeze_delivery(release: ReleaseName, request: DeliveryRequest, response: Response,
                    actor: Actor = Depends(actor_by_header)):
    if actor != Actor.reviewer:
        raise HTTPException(403)
    ids = sorted(set(request.task_ids))
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = delivery_by_name(conn, release)
        if existing:
            saved = existing["manifest"]
            if [row["id"] for row in saved["tasks"]] != ids or (saved["seed"], saved["per_annotator"]) != (
                    request.seed, request.per_annotator):
                raise HTTPException(409, "Delivery name already refers to another selection")
            response.status_code = 200
            return existing

        params = ",".join("?" for _ in ids)
        tasks = [dict(row) for row in conn.execute(
            f"SELECT id,sample,annotator,state,version FROM task WHERE id IN ({params}) ORDER BY id", ids)]
        missing = sorted(set(ids) - {row["id"] for row in tasks})
        pending = [row["id"] for row in tasks if row["state"] != "accepted"]
        if missing or pending:
            raise HTTPException(409, {"missing_task_ids": missing, "unapproved_task_ids": pending})

        events = defaultdict(list)
        for row in conn.execute(f"""
            SELECT task_id,version,actor,state FROM task_event
            WHERE task_id IN ({params}) ORDER BY task_id,version
            """, ids):
            events[row["task_id"]].append({field: row[field] for field in ("version", "actor", "state")})
        payload = build_manifest(release, tasks, events, request.per_annotator, request.seed)
        digest = fingerprint(payload)
        conn.execute("INSERT INTO delivery VALUES (?,?,?)", (release, canonical(payload).decode("utf-8"), digest))
        return {"manifest": payload, "sha256": digest}


@app.get("/deliveries/{release}")
def download_delivery(release: ReleaseName, actor: Actor = Depends(actor_by_header)):
    if actor not in {Actor.reviewer, Actor.dispatch}:
        raise HTTPException(403)
    with closing(db()) as conn:
        envelope = require_delivery(conn, release)
    return Response(canonical(envelope), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{release}.json"'})


@app.get("/deliveries/{release}/diff")
def delivery_diff(release: ReleaseName, base: str, actor: Actor = Depends(actor_by_header)):
    if actor not in {Actor.reviewer, Actor.dispatch}:
        raise HTTPException(403)
    with closing(db()) as conn, conn:
        conn.execute("BEGIN")
        before = require_delivery(conn, base)["manifest"]
        after = require_delivery(conn, release)["manifest"]
    return compare_manifests(before, after)
