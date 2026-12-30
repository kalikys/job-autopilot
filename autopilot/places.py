"""Title and place rules of config/profile.toml ([search], [places]) as compiled patterns.

Every list there holds regex fragments; plain words work as they are.
"""
import settings

WORLDWIDE = settings.words([r"worldwide", r"anywhere", r"global"])


def titles():
    return settings.words(settings.section("search").get("titles"))


def title_ok(title):
    skip = settings.words(settings.section("search").get("skip_titles"))
    return bool(title and titles().search(title) and not skip.search(title))


def skip_companies():
    return settings.words(settings.section("search").get("skip_companies"))


def home():
    """Where the candidate lives: any work there fits."""
    return settings.words(settings.section("places").get("home"))


def wanted():
    """Where the candidate is ready to move."""
    return settings.words(settings.section("places").get("wanted"))


def unwanted():
    return settings.words(settings.section("places").get("unwanted"))


def open_remote(text):
    """Does a region note ("Remote, EMEA") leave the candidate in?"""
    regions = settings.words(settings.section("places").get("remote_regions"))
    return bool(WORLDWIDE.search(text or "") or regions.search(text or "") or home().search(text or ""))
