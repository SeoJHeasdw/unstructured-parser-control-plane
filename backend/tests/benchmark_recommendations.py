"""임시 표준 DB와 합성 전송으로만 실행하는 대량 추천 부하 비교."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import llm
from app.config import Settings
from app.standards import designs, library, recommendation_runner
from main import create_app
from tests.test_recommendations import ROOT, draft
from tests.test_recommendation_runner import command, until
from tests.test_registration_metrics import Gateway


class DelayedGateway(Gateway):
    def __init__(self):
        super().__init__()
        self.lock = Lock()
        self.current = self.peak = 0

    def __call__(self, req, **kwargs):
        with self.lock:
            self.current += 1
            self.peak = max(self.peak, self.current)
        try:
            sleep(.01)
            return super().__call__(req, **kwargs)
        finally:
            with self.lock:
                self.current -= 1


def prepare(client, count):
    store = client.app.state.standards
    design = client.get(ROOT+"/designs/master").json()["design"]
    with store.session(write=True) as db:
        db.executemany("""INSERT INTO design_rows(design,line,payload,search,system,tbl,state)
            VALUES(?,?,?,?,?,?,?)""", ((design, n, *designs.fields(dict(
                line=n, system="MNT", schema="DATA", table="EQUIPMENT", column=f"EQNO_{n:04}", name="", abbr="")))
                for n in range(1, count+1)))
        db.execute("UPDATE designs SET total=? WHERE id=?", (count, design))
        revision = designs.metadata(db, design)["revision"]
    doc = library.save(store, "합성", "설비 관리", "인터뷰.txt", "EQUIPMENT 순서대로 부여하는 번호".encode())
    url = f"{ROOT}/designs/{design}/recommendations"
    body = draft(client, url, {"revision": revision, "filters": {"system": "MNT"}, "documents": [doc["id"]]})
    created = client.post(url, json=body)
    created.raise_for_status()
    return ROOT+"/recommendations/"+str(created.json()["id"])


def measure(count, slots):
    gateway = DelayedGateway()
    connection = llm.ModelConnection("primary", "", "https://synthetic.invalid", "fake", "synthetic")
    with (TemporaryDirectory(prefix="합성 시험 ") as folder,
          patch.object(recommendation_runner, "SLOTS", slots),
          patch.object(llm.request, "urlopen", gateway), patch.object(llm, "_context", lambda: None),
          patch.object(llm, "_accepted", {}),
          TestClient(create_app(Settings(Path(folder), models=(connection,)))) as client):
        url = prepare(client, count)
        command(client, url)
        until(client, url, timeout=300)
        report = client.get(url+"/metrics").json()
        requests = Counter(gateway.sent)
        assert report["states"] == {"completed": count} and not report["missing"]
        assert report["usage"]["attempts"] == len(gateway.sent) == 3*count+(count+99)//100
        assert report["outcomes"] == {"received": len(gateway.sent)} and report["timed"] == len(gateway.sent)
        assert report["usage"]["request_bytes"] == sum(map(len, gateway.sent))
        assert report["first_review_ms"] is not None and report["conflict_reasons"] == {"duplicate": 1, "definition": 1}
        assert report["choices"] == {} and 1 <= gateway.peak <= slots
        return {**report, "slots": slots, "peak": gateway.peak, "human_acceptance": None}, requests


def main():
    for count in (300, 500):
        baseline = None
        for slots in (1, 2, 4):
            report, requests = measure(count, slots)
            if baseline is None:
                baseline = requests
            assert requests == baseline, "동시 실행 수에 따라 전송 입력이 달라졌습니다."
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
