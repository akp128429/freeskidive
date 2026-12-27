from urllib.parse import parse_qs, urlsplit

from agent_loop import direct_action, route


def test_chrome_and_common_web_destinations_are_deterministic():
    assert direct_action("Open Chrome") == {"action": "open_app", "app": "Google Chrome"}
    assert direct_action("Open Gmail") == {"action": "open_url", "url": "https://mail.google.com/"}
    assert direct_action("YouTube kholo") == {"action": "open_url", "url": "https://www.youtube.com/"}
    assert route("Gmail kholo") == "browser"
    assert route("YouTube kholo") == "browser"


def test_youtube_and_google_search_queries_are_encoded():
    action = direct_action("Search YouTube for MacBook Air repair")
    assert action["action"] == "open_url"
    assert parse_qs(urlsplit(action["url"]).query)["search_query"] == ["MacBook Air repair"]
    action = direct_action("Google par MacBook Air 2017 battery search karo")
    assert parse_qs(urlsplit(action["url"]).query)["q"] == ["MacBook Air 2017 battery"]


def test_gmail_account_index_and_draft_are_opened_without_sending():
    action = direct_action("Open second Gmail account")
    assert action["url"] == "https://mail.google.com/mail/u/1/"
    action = direct_action("Write email to test@example.com subject Meeting update body I will join at 10 AM")
    query = parse_qs(urlsplit(action["url"]).query)
    assert query["to"] == ["test@example.com"]
    assert query["su"] == ["Meeting update"]
    assert query["body"] == ["I will join at 10 AM"]
