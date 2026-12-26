"""The built-in places, one file for each. A new one is a new file and a line in `BUILT_IN`."""

from collections.abc import Callable, Mapping

from salience.posting.contracts import Place
from salience.posting.places.bluesky import Bluesky
from salience.posting.places.discord import Discord
from salience.posting.places.facebook import Facebook
from salience.posting.places.instagram import Instagram
from salience.posting.places.linkedin import LinkedIn
from salience.posting.places.mastodon import Mastodon
from salience.posting.places.meta_threads import MetaThreads
from salience.posting.places.own_page import OwnPage
from salience.posting.places.peertube import PeerTube
from salience.posting.places.pinterest import Pinterest
from salience.posting.places.pixelfed import Pixelfed
from salience.posting.places.telegram import Telegram
from salience.posting.places.tiktok import TikTok
from salience.posting.places.youtube import YouTube

Maker = Callable[[Mapping[str, str]], Place]


def _place(maker: Maker) -> Maker:
    """Lets the type checker compare each place with the contract. It does not do so for classes in one dictionary."""
    return maker


# Each is made from the installation's settings, and takes only the ones it names.
BUILT_IN: Mapping[str, Maker] = {
    "own-page": _place(OwnPage),
    "youtube": _place(YouTube),
    "mastodon": _place(Mastodon),
    "bluesky": _place(Bluesky),
    "discord": _place(Discord),
    "facebook": _place(Facebook),
    "instagram": _place(Instagram),
    "linkedin": _place(LinkedIn),
    "peertube": _place(PeerTube),
    "pinterest": _place(Pinterest),
    "pixelfed": _place(Pixelfed),
    "telegram": _place(Telegram),
    "threads": _place(MetaThreads),
    "tiktok": _place(TikTok),
}

__all__ = ["BUILT_IN"]
