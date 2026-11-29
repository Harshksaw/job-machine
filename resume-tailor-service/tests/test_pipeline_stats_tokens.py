"""Token totals in the stats ledger, and model names recorded for CLI adapters."""
from app.pipeline import stats
from app.pipeline.adapters import _extract_cli_usage, _infer_cli_model
from app.pipeline.config import AdapterSpec
from app.pipeline.models import Attempt


def _attempt(i, tokens_in, tokens_out, model="m"):
    return Attempt(id=str(i), run_id="r", job_id="j", step="fit_score", adapter="a", model=model,
                   outcome="ok", duration_ms=100, tokens_in=tokens_in, tokens_out=tokens_out,
                   started_at=f"2026-11-29T10:00:0{i}+00:00")


def test_summary_sums_tokens_and_leaves_them_none_when_never_reported():
    row = stats._summary([_attempt(1, 100, 20), _attempt(2, None, None), _attempt(3, 50, 5)])
    assert (row["tokens_in"], row["tokens_out"], row["total_tokens"]) == (150, 25, 175)
    empty = stats._summary([_attempt(1, None, None)])
    assert (empty["tokens_in"], empty["tokens_out"], empty["total_tokens"]) == (None, None, None)


def test_cli_model_comes_from_the_spec_then_the_model_flag():
    flag = AdapterSpec(name="oc", type="cli", capabilities=["web"], command=["opencode", "run", "-m", "opencode/big-pickle", "{prompt}"])
    assert _infer_cli_model(flag) == "opencode/big-pickle"
    templated = AdapterSpec(name="x", type="cli", capabilities=["web"], family="fam", command=["tool", "--model", "{model}", "{prompt}"])
    assert _infer_cli_model(templated) == "fam"
    named = AdapterSpec(name="c", type="cli", capabilities=["web"], model="grok-4.7-medium", command=["cursor-agent", "{prompt}"])
    assert _infer_cli_model(named) == "grok-4.7-medium"


def test_cli_usage_takes_the_last_reported_counts():
    out = '{"usage": {"input_tokens": 10, "output_tokens": 2}}\n{"usage": {"input_tokens": 40, "output_tokens": 9}}'
    assert _extract_cli_usage(out, "") == {"tokens_in": 40, "tokens_out": 9}
    assert _extract_cli_usage("no usage here", "") == {}
