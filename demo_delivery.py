"""Run the annotation flow against a local API and save two example deliveries."""
import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def exercise(port, output):
    def call(method, path, actor, expected=200, body=None):
        options = {} if body is None else {"data": json.dumps(body).encode()}
        headers = {"X-Demo-Actor":actor, "Content-Type":"application/json"}
        try:
            response = urlopen(Request(f"http://127.0.0.1:{port}"+path, headers=headers, method=method,
                                       **options),timeout=5)
        except HTTPError as error:
            response = error
        with response:
            if response.status != expected:
                raise RuntimeError(f"{method} {path} returned {response.status}, expected {expected}")
            return json.load(response)

    def task(name, actor, accept=True):
        item = call("POST","/tasks","dispatch",201,{"sample":name,"annotator":actor})["id"]
        if accept:
            call("POST",f"/tasks/{item}/submit",actor,body={"version":1})
            call("POST",f"/tasks/{item}/review","reviewer",body={"version":2,"accepted":True})
        return item

    a1 = task("scene-01","annotator_a")
    a2 = task("scene-02","annotator_a")
    b1 = task("scene-03","annotator_b")
    pending = task("scene-04","annotator_b",accept=False)
    prefix = "demo-" + uuid4().hex[:8]
    draft = call("PUT",f"/deliveries/{prefix}-blocked","reviewer",409,{"task_ids":[pending]})
    print("BLOCKED",draft["detail"])
    for version, ids in (("old",[a1,b1]),("new",[a2,b1])):
        name = f"{prefix}-{version}"
        report = call("PUT",f"/deliveries/{name}","reviewer",201,
                      {"task_ids":ids,"per_annotator":2})
        stored = call("GET",f"/deliveries/{name}","dispatch")
        if report != stored:
            raise RuntimeError("Download differs from frozen manifest")
        print(name, report["sha256"], [row["shortage"] for row in report["manifest"]["review_sample"]])
        output.mkdir(parents=True,exist_ok=True)
        (output/f"{version}.json").write_text(json.dumps(stored,ensure_ascii=False,indent=2),encoding="utf-8")
    diff = call("GET",f"/deliveries/{prefix}-new/diff?base={prefix}-old","dispatch")
    if diff["added"] != [a2] or diff["removed"] != [a1]:
        raise RuntimeError("Unexpected release diff")
    print("DIFF",diff)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8023)
    parser.add_argument("--out",type=Path,default=Path("demo-output"))
    args=parser.parse_args()
    exercise(args.port,args.out)
