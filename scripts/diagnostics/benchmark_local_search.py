"""임시 저장소와 고정된 합성 벡터로 문서 목록 조회와 로컬 코사인 검색 시간을 잰다."""
import argparse
from array import array
import gc
import json
from pathlib import Path
import platform
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app import chunk_vectors, embedding
from app.repository import DocumentRepository


def measure(label, repeat, action):
    action()
    times = []
    for _ in range(repeat):
        start = perf_counter()
        action()
        times.append(round((perf_counter() - start) * 1000))
    print(label, "중앙값", median(times), "ms", times)


def benchmark(root, count, dims, repeat):
    repo = DocumentRepository(root / "documents.sqlite3")
    repo.initialize()
    cache = embedding.VectorCache(root / "vectors.sqlite3")
    env = {"EMBED_BASE_URL": "http://synthetic.invalid", "EMBED_MODELS": "test"}
    conn = embedding.find_connection("embed", env).for_model("test")
    vector = array("f", [0.5, 1] * ((dims + 1) // 2))[:dims]
    info = dict(model="test", dims=dims, prefix="", created_at="synthetic", count=1, storage="local",
                connection="embed", model_key=embedding.model_key(conn))
    info["collection"] = chunk_vectors._collection(info)
    with repo.connect() as sql:
        sql.executemany("""INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,seq)
                            VALUES (?,?,'txt',1,'completed','','','',?)""", ((str(i), f"{i}.txt", i+1) for i in range(count)))
        sql.executemany("INSERT INTO parse_runs(document_id,run_id,warnings,locations) VALUES (?,'run','[]','[]')",
                        ((str(i),) for i in range(count)))
        sql.execute("UPDATE documents SET latest_success_run_id='run'")
        sql.executemany("""INSERT INTO chunk_sets (document_id,run_id,strategy_key,strategy,state,chunk_count,created_at,revision,embedding)
                            VALUES (?,'run','s','{}','ready',1,'','r',?)""", ((str(i), json.dumps(info)) for i in range(count)))
        sql.executemany("INSERT INTO chunks (document_id,run_id,strategy_key,idx,data) VALUES (?,'run','s',0,?)",
                        ((str(i), json.dumps({"text": f"line{i}", "index": 0})) for i in range(count)))
    for start in range(0, count, 512):
        cache.put_many(info["model_key"], "", [(embedding.text_hash(f"line{i}"), vector) for i in range(start, min(count, start+512))])
    group = chunk_vectors.collections(repo)["collections"][0]["id"]
    body = dict(collection=group, question="sample", allow_model=True)

    def inventory():
        assert chunk_vectors.inventory(repo, env, "", "", 0, 50)["counts"]["linked"] == count

    def search():
        results = chunk_vectors.search(repo, body, env, cache)["matches"]
        assert len(results) == min(5, count) and all(abs(item["score"] - 1) < 1e-6 for item in results)

    print(platform.system(), platform.python_version(), "합성 문서·청크", count, "차원", dims)
    with patch.object(embedding, "embed_batch", return_value=embedding.EmbedResponse([vector], 0, 0)):
        measure("벡터 관리 첫 50건", repeat, inventory)
        measure("로컬 의미 검색 상위 5건", repeat, search)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=10000)
    parser.add_argument("--dims", type=int, default=1024)
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    if min(args.documents, args.dims, args.repeat) < 1:
        parser.error("문서 수, 차원과 반복 수는 양수여야 합니다.")
    with TemporaryDirectory() as directory:
        benchmark(Path(directory), args.documents, args.dims, args.repeat)
        gc.collect()
