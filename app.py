"""Route synthetic annotation tasks through assignment, submission and two-person review."""
from contextlib import closing
from enum import Enum
import os
import sqlite3
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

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
