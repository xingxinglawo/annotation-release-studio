import os
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from app import app

def post(url, actor, body):
    return client.post(url,headers={"x-demo-actor":actor},json=body)

with TemporaryDirectory() as directory:
    os.environ["REVIEW_DB"]=str(Path(directory)/"workflow.sqlite")
    client=TestClient(app)
    assert post("/tasks","dispatch",{"sample":"mock-image-01","annotator":"annotator_a"}).status_code==201
    assert post("/tasks/1/submit","annotator_b",{"version":1}).status_code==403
    assert post("/tasks/1/submit","annotator_a",{"version":1}).json()["version"]==2
    assert post("/tasks/1/review","annotator_a",{"version":2,"accepted":True}).status_code==403
    assert post("/tasks/1/review","reviewer",{"version":2,"accepted":False}).json()["state"]=="rework"
    assert post("/tasks/1/submit","annotator_a",{"version":3}).json()["version"]==4
    assert post("/tasks/1/review","reviewer",{"version":2,"accepted":True}).status_code==409
    assert post("/tasks/1/review","reviewer",{"version":4,"accepted":True}).json()["state"]=="accepted"
    events=client.get("/tasks/1/events",headers={"x-demo-actor":"reviewer"}).json()
    assert [event["state"] for event in events]==["assigned","submitted","rework","submitted","accepted"]
    print("PASS: five audit stages, other annotator and self-review rejected, stale approval blocked")
