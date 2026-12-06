from scanner import exclude
from scanner.config import load_config


def cfg():
    c = load_config()
    c["exclude"] = {"authors": ["elonmusk", "saylor", "inversebrah"], "names": ["musk", "saylor", "inversebrah"]}
    return c


def test_own_posts_are_dropped():
    assert exclude.excluded({"author": "elonmusk", "text": "gm"}, cfg())


def test_replies_and_quotes_to_them_are_dropped():
    p = {"author": "MarioNawfal", "text": "lol", "context_author": "ElonMusk", "context": "something"}
    assert exclude.excluded(p, cfg())


def test_news_or_posts_naming_them_are_dropped():
    assert exclude.excluded({"author": "news", "text": "Elon Musk says a new dog coin is coming"}, cfg())
    assert exclude.excluded({"author": "news", "title": "Saylor buys more bitcoin"}, cfg())


def test_unrelated_posts_pass():
    assert not exclude.excluded({"author": "MarioNawfal", "text": "Dog coin trending on pump.fun"}, cfg())
    assert not exclude.excluded({"author": "Dexerto", "text": "Nvidia CEO Jensen Huang on stage"}, cfg())
