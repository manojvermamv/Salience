"""The built-in places, one file for each. A new one is a new file and a line in `BUILT_IN`."""

from collections.abc import Callable, Mapping

from salience.posting.contracts import Place
from salience.posting.places.mastodon import Mastodon
from salience.posting.places.own_page import OwnPage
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
}

__all__ = ["BUILT_IN"]
