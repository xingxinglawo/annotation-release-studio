import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import app
from delivery import verify_manifest

client = TestClient(app)


def request(method, path, actor, **options):
    return client.request(method, path, headers={"x-demo-actor": actor}, **options)


def create(owner="annotator_a", accept=True):
    created = request("POST", "/tasks", "dispatch", json={"sample": "student-mock", "annotator": owner})
    key = created.json()["id"]
    if accept:
        assert request("POST", f"/tasks/{key}/submit", owner, json={"version":1}).status_code == 200
        assert request("POST", f"/tasks/{key}/review", "reviewer",
                       json={"version":2,"accepted":True}).status_code == 200
    return key


def freeze(name, ids, actor="reviewer", **options):
    return request("PUT", f"/deliveries/{name}", actor, json={"task_ids": ids, **options})


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {"REVIEW_DB": str(Path(self.temp.name) / "annotations.sqlite")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_requires_reviewer_and_all_tasks_approved(self):
        approved = create()
        pending = create(accept=False)
        self.assertEqual(freeze("r1",[approved],actor="dispatch").status_code,403)
        invalid = freeze("r1",[pending,999]).json()["detail"]
        self.assertEqual(invalid,{"missing_task_ids":[999],"unapproved_task_ids":[pending]})
        self.assertEqual(request("GET","/deliveries/r1","reviewer").status_code,404)
        self.assertEqual(freeze("r1",[approved]).status_code,201)

    def test_retry_and_download_match_original_manifest(self):
        first, second = create(), create("annotator_b")
        original = freeze("r1",[first,second]).json()
        self.assertTrue(verify_manifest(original))
        repeat = freeze("r1",[second,first,second])
        self.assertEqual(repeat.status_code,200)
        self.assertEqual(repeat.json(), original)
        mismatch = freeze("r1",[first,second],seed="different")
        self.assertEqual(mismatch.status_code,409)
        download = request("GET","/deliveries/r1","dispatch")
        self.assertIn('filename="r1.json"',download.headers["content-disposition"])
        self.assertEqual(download.json(),original)
        self.assertEqual(len(download.json()["manifest"]["tasks"][0]["events"]),3)

    def test_stratified_sampling_and_snapshot_difference(self):
        first,second,third = create(),create(),create("annotator_b")
        prior = freeze("r1",[first,third],per_annotator=2).json()
        latest = freeze("r2",[second,third],per_annotator=2).json()
        self.assertEqual([row["shortage"] for row in latest["manifest"]["review_sample"]],[1,1])
        result = request("GET","/deliveries/r2/diff?base=r1","dispatch").json()
        self.assertEqual((result["added"],result["removed"],result["changed"]),([second],[first],[]))
        self.assertEqual(request("GET","/deliveries/r1","reviewer").json(),prior)

    def test_digest_detects_local_edit(self):
        approved = create()
        good = freeze("r1",[approved]).json()
        edited = json.loads(json.dumps(good))
        edited["manifest"]["tasks"][0]["sample"]="edited"
        self.assertFalse(verify_manifest(edited))
        self.assertEqual(request("GET","/deliveries/r1","annotator_a").status_code,403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
