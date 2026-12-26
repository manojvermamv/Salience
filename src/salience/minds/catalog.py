"""What models cost and whether they see, from the open catalogue that opencode reads too. Asked only when the owner
chooses a model, never while anything is made. It is told nothing: the whole list is fetched."""

from __future__ import annotations

from typing import Any

import httpx

from salience.minds.connections import NotConnected, Price

ADDRESS = "https://models.dev/api.json"


def fetched(address: str = ADDRESS) -> dict[str, Any]:
    try:
        answer = httpx.get(address, timeout=30, follow_redirects=True).raise_for_status()
        found = answer.json()
    except (httpx.HTTPError, ValueError):
        raise NotConnected("The list of models could not be fetched. Give the prices yourself, or try again.") from None
    return found if isinstance(found, dict) else {}


def models(catalog: dict[str, Any], provider: str) -> dict[str, Price]:
    """The provider's models that write text and whose price is known, the newest first."""
    listed = (catalog.get(provider) or {}).get("models") or {}
    newest = sorted(listed.items(), key=lambda one: str(one[1].get("release_date", "")), reverse=True)
    found = {}
    for name, told in newest:
        cost, forms = told.get("cost") or {}, told.get("modalities") or {}
        if "text" in (forms.get("output") or []) and "input" in cost and "output" in cost:
            found[name] = Price(asked=cost["input"], answered=cost["output"], sees="image" in (forms.get("input") or []))
    return found
