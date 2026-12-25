"""Shapes that more than one part of the program writes and reads."""

from typing import Any, Literal

Detail = dict[str, Any]
WhoCanSee = Literal["only_me", "with_link", "everyone"]
