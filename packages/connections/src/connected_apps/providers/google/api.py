"""Google's APIs, as `providers/api.py` calls one."""
import httpx

from connected_apps.providers.api import Api

# 403s that mean "slow down", not "you may not".
_RATE_LIMITS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})


def _reasons(response: httpx.Response) -> set[str]:
    """The error reasons Google names. Only compared with the list above: a body is never repeated to anyone."""
    try:
        errors = response.json()["error"]["errors"]
        return {str(error["reason"]) for error in errors}
    except (ValueError, KeyError, TypeError):
        return set()


class Google(Api):
    provider = "google"

    @staticmethod
    def busy(response: httpx.Response) -> bool:
        return response.status_code == 429 or (response.status_code == 403 and bool(_reasons(response) & _RATE_LIMITS))
