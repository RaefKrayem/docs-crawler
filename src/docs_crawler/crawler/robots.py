"""robots.txt policy: may the crawler fetch this URL, and how slowly?

The rules for a robots.txt that could not be read follow RFC 9309: a missing file
(4xx) means "no rules", while a server error or no answer means "stay away for now".
"""

from enum import Enum

from protego import Protego

TOO_MANY_REQUESTS = 429


class _Mode(Enum):
    RULES = "rules"
    ALLOW_ALL = "allow_all"
    DISALLOW_ALL = "disallow_all"


class RobotsPolicy:
    """The parsed answer to one host's /robots.txt."""

    def __init__(self, mode: _Mode, parser: Protego | None = None) -> None:
        self._mode = mode
        self._parser = parser

    @classmethod
    def from_response(cls, status: int | None, body: str) -> "RobotsPolicy":
        """Build the policy from the robots.txt fetch; `status` is None if it never answered.

        - 2xx: follow the rules in `body`.
        - 4xx (404, 401, 403, ...): there is no robots.txt, so everything is allowed.
        - 429, 5xx, an unfollowed 3xx or no answer: disallow everything until the file
          can be fetched again.

        429 is treated like a server error, not like a missing file: the site is asking
        us to slow down, so crawling it freely would be the wrong answer.
        """
        if status is not None and 200 <= status < 300:
            return cls(_Mode.RULES, Protego.parse(body))
        if status is not None and 400 <= status < 500 and status != TOO_MANY_REQUESTS:
            return cls(_Mode.ALLOW_ALL)
        return cls(_Mode.DISALLOW_ALL)

    def allows(self, url: str, user_agent: str) -> bool:
        """Return True if `user_agent` may fetch `url` (a full URL on this host)."""
        if self._mode is _Mode.RULES and self._parser is not None:
            return self._parser.can_fetch(url, user_agent)
        return self._mode is _Mode.ALLOW_ALL

    def crawl_delay(self, user_agent: str) -> float | None:
        """Return the site's Crawl-delay in seconds for `user_agent`, or None if not set."""
        if self._mode is _Mode.RULES and self._parser is not None:
            return self._parser.crawl_delay(user_agent)
        return None
