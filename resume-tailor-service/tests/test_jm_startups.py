"""scripts/jm.py --startups: small companies from any source, never big names, YC or staffing."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "jm.py"
spec = importlib.util.spec_from_file_location("jm_script", SCRIPT)
jm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jm)


def _job(company, role="Software Engineer", source="LinkedIn (browser sweep)", **kw):
    return {"company": company, "role": role, "source": source, "priority": "normal", "notes": "", **kw}


def test_a_small_company_from_any_source_counts():
    assert jm.small_startup(_job("Mytra"))
    assert jm.small_startup(_job("InsCipher", source="jobright"))


def test_big_names_low_priority_and_large_headcount_do_not():
    assert not jm.small_startup(_job("Optum"))
    assert not jm.small_startup(_job("Venmo", priority="low"))
    assert not jm.small_startup(_job("Acme", notes="Acme has about 12,000 employees worldwide."))
    assert not jm.small_startup(_job("Twilio"))


def test_yc_and_staffing_firms_do_not():
    assert not jm.small_startup(_job("Tiny", source="YC Work at a Startup"))
    assert not jm.small_startup(_job("Acme Staffing"))


def test_universities_institutes_and_big_brands_do_not():
    for name in ("University of Rochester", "Buck Institute for Research on Aging", "Audible",
                 "Motorola Solutions (Hyper)", "JPMorganChase", "24-MAG | Remote | Software Engineer"):
        assert not jm.small_startup(_job(name)), name
