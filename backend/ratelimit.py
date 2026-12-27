import ipaddress
import math
import threading
import time
from collections import OrderedDict

WINDOW_SECONDS = 15 * 60


class RateLimiter:
    """Thread-safe fixed-window counter. Remembers at most max_keys keys (least recently used go first)."""

    def __init__(self, limit, window=WINDOW_SECONDS, max_keys=10_000):
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._hits = OrderedDict()  # key -> (count, window end)
        self._lock = threading.Lock()

    def hit(self, key):
        """Count one attempt. Returns 0 if allowed, otherwise the seconds left to wait."""
        now = time.monotonic()
        with self._lock:
            count, ends = self._hits.pop(key, (0, 0))
            if now >= ends:
                count, ends = 0, now + self.window
            allowed = count < self.limit
            self._hits[key] = (count + allowed, ends)
            if len(self._hits) > self.max_keys:
                self._hits.popitem(last=False)
            return 0 if allowed else math.ceil(ends - now)

    def undo(self, key):
        """Take back one attempt."""
        with self._lock:
            if key in self._hits:
                count, ends = self._hits[key]
                self._hits[key] = (max(0, count - 1), ends)

    def reset(self, key):
        with self._lock:
            self._hits.pop(key, None)

    def clear(self):
        with self._lock:
            self._hits.clear()


# Attempts are counted before the password is checked, so parallel requests can't slip past.
login_pair_limiter = RateLimiter(limit=10)   # failures per (client IP, email)
login_ip_limiter = RateLimiter(limit=100)    # failures per client IP, any email
signup_ip_limiter = RateLimiter(limit=30, window=60 * 60)


def client_ip(request):
    """
    The client's IP (IPv6 grouped by /64), or None when it can't identify a client.
    Loopback counts as None: it means the reverse proxy isn't forwarding the real IP,
    so everybody shares it and a per-IP cap would lock out all users at once.
    """
    try:
        ip = ipaddress.ip_address(request.client.host)
    except (AttributeError, ValueError):
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return None
    if ip.version == 6:
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def start_login(ip, email):
    """Count a login attempt. Returns 0 if allowed, otherwise the seconds left to wait."""
    pair = _pair(ip, email)
    wait = login_pair_limiter.hit(pair)
    if not wait and ip:
        wait = login_ip_limiter.hit(ip)
        if wait:
            login_pair_limiter.undo(pair)
    return wait


def login_succeeded(ip, email):
    """Only failures count: forget this pair and give the IP its attempt back."""
    login_pair_limiter.reset(_pair(ip, email))
    if ip:
        login_ip_limiter.undo(ip)


def undo_login(ip, email):
    """The attempt was neither a success nor a failure (e.g. the database is down): don't count it."""
    login_pair_limiter.undo(_pair(ip, email))
    if ip:
        login_ip_limiter.undo(ip)


def _pair(ip, email):
    return ip, email.strip().lower()[:254]


class TokenBucket:
    """Allows `rate` calls per second on average, and up to `burst` at once. For use by one connection."""

    def __init__(self, rate, burst, clock=time.monotonic):
        self._rate = rate
        self._burst = burst
        self._clock = clock
        self._tokens = burst
        self._updated = clock()

    def take(self):
        now = self._clock()
        self._tokens = min(self._burst, self._tokens + (now - self._updated) * self._rate)
        self._updated = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True
