import numpy as np
import pytest

from signal_lab.data import REGIMES, load_csv, synthetic


@pytest.mark.parametrize("regime", REGIMES)
def test_same_seed_same_bars(regime):
    a, b, c = synthetic(regime, seed=1), synthetic(regime, seed=1), synthetic(regime, seed=2)
    assert np.array_equal(a.close, b.close) and not np.array_equal(a.close, c.close)


def test_regimes_have_the_shape_their_name_says():
    def moves(regime):
        closes = [synthetic(regime, seed=s).close for s in range(50)]
        return np.median([c[-1] / c[0] for c in closes])

    assert 0.95 < moves("range") < 1.05
    assert moves("trend") > 1.2
    assert moves("crash") < 0.7


def write(tmp_path, text):
    path = tmp_path / "p.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_csv_import(tmp_path):
    b = load_csv(write(tmp_path, "Date,Volume,Open,High,Low,Close\n"
                                 "2024-01-01,5,10,12,9,11\n2024-01-02T09:00:00+09:00,5,11,13,10,12\n"))
    assert b.open.tolist() == [10, 11] and b.close.tolist() == [11, 12]
    assert str(b.ts[1]) == "2024-01-02T00:00:00"  # converted to UTC


HEAD = "date,open,high,low,close\n"


@pytest.mark.parametrize("text", [
    "", "a,b\n1,2\n", HEAD,
    HEAD + "2024-01-01,1,1,1,1\n2024-01-01,1,1,1,1\n",  # duplicate time
    HEAD + "2024-01-02,1,1,1,1\n2024-01-01,1,1,1,1\n",  # out of order
    HEAD + "2024-01-01,1,1,1,1\n2024-01-02,1,1,1,oops\n",
    HEAD + "2024-01-01,1,1,1,1\n2024-01-02,1,1,1\n",
    HEAD + "2024-01-01,1,1,1,1\n2024-01-02,1,1,1,nan\n",
    HEAD + "2024-01-01,1,1,1,1\n2024-01-02,1,1,1,-1\n",
    HEAD + "2024-01-01,1,1,1,1\n2024-01-02,1,1,1,5\n",  # high below close
])
def test_bad_csv_is_rejected(tmp_path, text):
    with pytest.raises(ValueError):
        load_csv(write(tmp_path, text))
