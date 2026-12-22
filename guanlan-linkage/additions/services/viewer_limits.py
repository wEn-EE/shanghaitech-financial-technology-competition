"""Separate guest and administrator login quotas, preserving explicit overrides."""
import os


def login_quota(path, ip):
    if path == "/api/guest":
        return "guest:" + ip, int(os.getenv("GUEST_RPM", os.getenv("AUTH_RPM", "150")))
    return "auth:" + ip, int(os.getenv("AUTH_RPM", "30"))


def read_quota(user, ip):
    if user["role"] == "viewer":
        return "api:" + ip, int(os.getenv("VIEWER_RPM", os.getenv("API_RPM", "2400")))
    return "api:" + user["sub"], int(os.getenv("API_RPM", "600"))


def socket_quota(user):
    return int(os.getenv("VIEWER_WS_RPM", "150")) if user["role"] == "viewer" else 60
