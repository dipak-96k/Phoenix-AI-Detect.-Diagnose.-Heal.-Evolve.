import pytest

from phoenix.evaluation import FEATURES, evaluate


def test_chronological_ml_evaluation():
    pytest.importorskip("sklearn")
    rows = []
    for i in range(60):
        fault = int(i % 5 == 4)
        vals = [1, fault * 0.9, 0.1 + fault, 0, 0]
        rows.append(
            dict(at=f"{i:03d}", label=str(fault), rule=str(fault), **dict(zip(FEATURES, vals)))
        )
    result = evaluate(list(reversed(rows)))
    assert result["split"] == [36, 12, 12]
    assert result["held_out"][0]["at"] == "048"
    assert result["rule"]["false_alert_windows"] == 0
    assert all(r["model_version"] == result["version"] for r in result["held_out"])
    with pytest.raises(ValueError):
        evaluate(rows[:10])
