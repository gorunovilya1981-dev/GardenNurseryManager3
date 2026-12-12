from garden_nursery_manager.printing.order_print import amount_in_words

def test_amount_in_words_russian_rubles_and_kopecks():
    assert amount_in_words(123456) == "одна тысяча двести тридцать четыре рубля 56 копеек"
    assert amount_in_words(100) == "один рубль 00 копеек"
    assert amount_in_words(200) == "два рубля 00 копеек"
    assert amount_in_words(1100) == "одиннадцать рублей 00 копеек"
    assert amount_in_words(0) == "ноль рублей 00 копеек"

def test_amount_in_words_rejects_negative_values():
    import pytest
    with pytest.raises(ValueError):
        amount_in_words(-1)
