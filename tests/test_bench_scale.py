from fieldbook_memory import bench_scale


def test_generate_and_measure_small(tmp_path):
    rows = bench_scale.run([60], keep=tmp_path)
    r = rows[0]
    assert r["size"] == 60 and r["notes"] == 60
    assert r["files"] > r["notes"]                    # entities too
    assert r["cold_ms"] > 0 and r["pack_p95_ms"] >= r["pack_p50_ms"] >= 0
    assert r["embed_cache_mb"] > 0
    assert "Gate not evaluated" in bench_scale.verdict(rows)
    # the generated vault is valid: reused on a second run
    assert bench_scale.run([60], keep=tmp_path)[0]["notes"] == 60


def test_verdict_gate():
    ok = [{"size": 20000, "cold_ms": 100.0, "pack_p95_ms": 50.0}]
    slow = [{"size": 20000, "cold_ms": 2500.0, "pack_p95_ms": 50.0}]
    assert "not needed" in bench_scale.verdict(ok)
    assert "NEEDED" in bench_scale.verdict(slow)
