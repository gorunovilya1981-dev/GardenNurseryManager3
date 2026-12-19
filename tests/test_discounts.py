import pytest
from garden_nursery_manager.services.discount_service import calculate_order

def test_line_and_order_percent_discounts():
    result=calculate_order([{"qty":2,"unit_price_kop":10000,"discount_type":"percent","discount_value":10}], "percent", 10)
    assert result["line_discount_total_kop"]==2000
    assert result["order_discount_kop"]==1800
    assert result["total_kop"]==16200

def test_fixed_discount_and_remainder_allocation():
    result=calculate_order([{"qty":1,"unit_price_kop":100},{"qty":1,"unit_price_kop":200}], "fixed", "0.01")
    assert sum(x["allocated_order_discount_kop"] for x in result["lines"])==1
    assert result["total_kop"]==299

def test_discount_percent_limit():
    with pytest.raises(ValueError):
        calculate_order([{"qty":1,"unit_price_kop":100}], "percent", 80)


@pytest.mark.parametrize("weights, discount", [([1, 1, 1, 1], "0.02"), ([1, 1, 1, 0], "0.01"), ([1, 1, 1, 1, 0], "0.02")])
def test_exact_allocation(weights, discount):
    result = calculate_order([{"qty": 1, "unit_price_kop": w} for w in weights], "fixed", discount)
    assert sum(x["allocated_order_discount_kop"] for x in result["lines"]) == result["order_discount_kop"]
    assert sum(x["total_kop"] for x in result["lines"]) == result["total_kop"]
    assert all(0 <= x["allocated_order_discount_kop"] <= x["line_net_kop"] for x in result["lines"])
