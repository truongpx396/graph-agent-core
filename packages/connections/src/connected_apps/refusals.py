"""Why a connected-app call did not run, as a kind and words for the model and the person (specs/038 data-model.md, the port's `Refusal`).

The words never carry a provider's body. `not_connected` and `needs_reconnect` are the two a client turns into a connect card (FR-046); the
rest it shows as text.
"""
from dataclasses import dataclass
from typing import Literal

RefusalKind = Literal["not_connected", "needs_reconnect", "missing_scope", "account_changed", "provider_unavailable", "provider_refused"]

_WORDS: dict[str, str] = {
    "not_connected": "{app} is not connected for you or your team. Connect an account on the Apps page, then ask again.",
    "needs_reconnect": "The {app} account needs to be connected again before it can be used.",
    "missing_scope": "The connected {app} account was not given a permission this needs. Reconnect it on the Apps page and allow every item the sign-in lists.",
    "account_changed": "The {app} account changed after this was approved, so nothing was done. Ask again to use the account now chosen.",
    "provider_unavailable": "{app} did not answer, so nothing was done. Try again in a moment.",
    "provider_refused": "{app} refused the request.",
}


@dataclass(frozen=True)
class Refused:
    kind: RefusalKind
    app: str
    app_name: str
    message: str


def refused(kind: RefusalKind, app: str, app_name: str, words: str | None = None) -> Refused:
    """`words` replaces the kind's own when the package knows more (never the provider's text)."""
    return Refused(kind=kind, app=app, app_name=app_name, message=(words or _WORDS[kind]).format(app=app_name))
