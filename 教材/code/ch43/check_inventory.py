"""Compare one installed file with its package inventory, without modifying the environment."""
import base64
import hashlib
from importlib.metadata import distribution


def matches(content, expected):
    raw = hashlib.sha256(content).digest()
    actual = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return actual == expected


if __name__ == "__main__":
    package = distribution("aiohttp")
    entry = next(p for p in package.files if str(p).replace(chr(92), "/") == "aiohttp/web_app.py")
    if not entry.hash or entry.hash.mode != "sha256":
        raise SystemExit("SHA-256 inventory unavailable")
    content = entry.locate().read_bytes()
    original = matches(content, entry.hash.value)
    changed = matches(content + b"\n", entry.hash.value)
    print(package.version, len(content), original, changed)
    if not original or changed:
        raise SystemExit("inventory check failed")
