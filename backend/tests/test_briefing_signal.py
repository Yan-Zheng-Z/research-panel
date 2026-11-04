from panel.briefing.signal import (
    market_signal,
    overnight_signal,
    streaks,
    style_spreads,
    turnover_change,
)


def test_market_signal_thresholds():
    assert market_signal(60, 40) == "偏暖"
    assert market_signal(40, 60) == "偏冷"
    assert market_signal(50, 50) == "中性"
    assert market_signal(None, 1) is None
    assert market_signal(0, 0) is None


def test_overnight_signal():
    assert overnight_signal([0.1, -0.2, 0.25]) == "隔夜平稳"
    assert overnight_signal([0.8, 0.5, -0.4]) == "隔夜偏强"
    assert overnight_signal([-1, -0.5, 0.4]) == "隔夜偏弱"
    assert overnight_signal([]) is None


def test_turnover_change():
    assert turnover_change(16200, 14464.29) == 12.0
    assert turnover_change(1, None) is None
    assert turnover_change(1, 0) is None


def test_style_spreads():
    got = style_spreads({"中证1000": 2.31, "沪深300": 1.11, "创业板指": 2.03, "上证50": 0.8})
    assert got == {"中证1000减沪深300": 1.2, "创业板指减上证50": 1.23}


def test_style_spreads_missing_index_omits_key():
    got = style_spreads({"中证1000": 2.31, "沪深300": 1.11, "创业板指": 2.03})
    assert got == {"中证1000减沪深300": 1.2}


def test_streaks():
    assert streaks(["半导体", "银行"], [["半导体", "煤炭"], ["半导体"], ["银行"]]) == {
        "半导体": 3,
        "银行": 1,
    }
