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
