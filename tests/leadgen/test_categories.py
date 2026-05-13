from trades_agency.leadgen.categories import ICP_CATEGORIES


def test_categories_has_exactly_ten():
    assert len(ICP_CATEGORIES) == 10


def test_categories_are_unique():
    assert len(ICP_CATEGORIES) == len(set(ICP_CATEGORIES))


def test_categories_are_non_empty_stripped_strings():
    for cat in ICP_CATEGORIES:
        assert isinstance(cat, str)
        assert cat.strip() == cat
        assert len(cat) > 0


def test_categories_includes_high_priority():
    # Sanity check — these are the top-priority categories per spec
    assert "HVAC contractor" in ICP_CATEGORIES
    assert "Plumber" in ICP_CATEGORIES
    assert "Locksmith" in ICP_CATEGORIES
