from trades_agency.leadgen.scoring.review_keywords import (
    count_keywords,
    aggregate_signals,
)


def test_count_keywords_detects_after_hours():
    text = "They came in the evening when our furnace died on a weekend."
    result = count_keywords(text)
    assert result["after_hours"] >= 2  # "evening" + "weekend"


def test_count_keywords_detects_voicemail():
    text = "I left a voicemail and they never called back."
    result = count_keywords(text)
    assert result["voicemail"] >= 1


def test_count_keywords_detects_emergency():
    text = "Had a burst pipe emergency and they came right away."
    result = count_keywords(text)
    assert result["emergency"] >= 2  # "emergency" + "right away" + "burst pipe"


def test_count_keywords_is_case_insensitive():
    text = "BURST PIPE EMERGENCY at midnight!"
    result = count_keywords(text)
    assert result["emergency"] >= 2


def test_count_keywords_uses_word_boundaries():
    # 'emergencyroom.com' should NOT trigger 'emergency' (no word boundary after)
    text = "See emergencyroom.com for medical issues."
    result = count_keywords(text)
    assert result["emergency"] == 0


def test_count_keywords_empty_text_returns_zeros():
    result = count_keywords("")
    assert result == {"after_hours": 0, "voicemail": 0, "emergency": 0}


def test_aggregate_signals_sums_across_reviews():
    reviews = [
        {"text": "Came on a Sunday, 24/7 service."},
        {"text": "Left a voicemail, called back same day."},
        {"text": "Burst pipe emergency!"},
    ]
    result = aggregate_signals(reviews)
    assert result["after_hours"] >= 2  # "Sunday" + "24/7"
    assert result["voicemail"] >= 1
    assert result["emergency"] >= 2  # "burst pipe" + "emergency"
