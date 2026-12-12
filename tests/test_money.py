from garden_nursery_manager.services.money_service import to_kopecks, rub

def test_money_rounding_half_up():
    assert to_kopecks("1.005") == 101
    assert to_kopecks("12.34") == 1234

def test_rub_format():
    assert rub("1234.5") == "1 234.50 ₽"
