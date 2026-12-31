import pytest
from datascope.analysis import distribution_hint


@pytest.mark.parametrize("a,n,b,m,expected", [
    (7,10,5,10,"差异较大"), (5,10,7,10,"差异较大"),
    (3,10,1,2,"差异较大"), (699,1000,1,2,""),
    (701,1000,1,2,"差异较大"), (0,10,2,3,"训练缺失"),
    (1,2,0,0,"测试缺失"),
])
def test_threshold(a,n,b,m,expected):
    assert distribution_hint(a,n,b,m) == expected
