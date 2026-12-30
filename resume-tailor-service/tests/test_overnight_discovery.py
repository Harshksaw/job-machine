import importlib.util
from pathlib import Path

import httpx

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight_discovery.py"
spec = importlib.util.spec_from_file_location("overnight_discovery", SCRIPT)
od = importlib.util.module_from_spec(spec)
spec.loader.exec_module(od)


def test_needs_outreach_skips_ready_dossiers_that_already_had_one():
    ready = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    runs = [{"job_id": "b", "pipeline": "outreach"}, {"job_id": "c", "pipeline": "packet"}]
    assert od.needs_outreach(ready, runs) == ["a", "c"]


def test_run_pass_triggers_searches_reconciler_and_outreach_only():
    posts = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            posts.append((req.url.path, req.content.decode()))
            if req.url.path.endswith("/reconciler/run"):
                return httpx.Response(200, json={"actions": [{"company": "Acme"}]})
            return httpx.Response(200, json={"queued": [{"id": "r"}]})
        if req.url.path == "/api/jobs":
            status = req.url.params["status"]
            return httpx.Response(200, json=[{"id": "x"}] if status == "ready" else [{"id": "d1"}, {"id": "d2"}])
        return httpx.Response(200, json=[])

    with httpx.Client(base_url="http://jm.test", transport=httpx.MockTransport(handler)) as http:
        out = od.run_pass(http)
    paths = [p for p, _ in posts]
    assert paths.count("/api/pipeline/runs") == 4 and "/api/pipeline/reconciler/run" in paths
    assert '"outreach"' in posts[-1][1] and '"x"' in posts[-1][1]
    assert out["reconciler_enqueued"] == ["Acme"] and out["outreach_queued"] == 1
    assert out["discovered"] == 2 and out["ready"] == 1
