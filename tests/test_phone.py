from garden_nursery_manager.services.phone_service import normalize_phone

def test_phone_normalization():
    assert normalize_phone("8 (999) 123-45-67")=="+79991234567"
    assert normalize_phone("+7 999 123 45 67")=="+79991234567"
    assert normalize_phone("9991234567")=="+79991234567"
