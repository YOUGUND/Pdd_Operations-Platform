"""账号与会话：PBKDF2 密码哈希 + 数据库会话 token + HttpOnly Cookie。"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from . import db

SESSION_COOKIE = "ec_session"
SESSION_DAYS = 7
_PBKDF2_ITER = 200_000


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), _PBKDF2_ITER)
    return f"pbkdf2${_PBKDF2_ITER}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, hexdigest = stored.split("$", 3)
        if algo != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iters)
        )
        return hmac.compare_digest(digest.hex(), hexdigest)
    except (ValueError, TypeError):
        return False


def ensure_admin() -> tuple[str, str] | None:
    """首次运行创建 admin 账号，密码随机并写入 data/初始密码.txt。"""
    count = db.query_one("SELECT COUNT(*) AS n FROM users")
    if count and count["n"] > 0:
        return None
    username = "admin"
    password = os.environ.get("EC_ADMIN_PASSWORD") or secrets.token_urlsafe(9)
    db.execute(
        "INSERT INTO users(username, password_hash, role, must_change, created_at) VALUES(?,?,?,?,?)",
        (username, hash_password(password), "admin", 1, iso(now_utc())),
    )
    path = os.path.join(db.DATA_DIR, "初始密码.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(
            "电商中台初始管理员账号\n"
            "--------------------\n"
            f"用户名：{username}\n"
            f"密码：{password}\n\n"
            "登录后请到「设置 → 修改密码」改成自己的密码。\n"
        )
    return username, password


def create_session(user_id: int, ip: str = "", ua: str = "") -> dict:
    token = secrets.token_urlsafe(32)
    created = now_utc()
    expires = created + timedelta(days=SESSION_DAYS)
    db.execute(
        "INSERT INTO sessions(token, user_id, created_at, expires_at, ip, ua) VALUES(?,?,?,?,?,?)",
        (token, user_id, iso(created), iso(expires), ip, ua[:200]),
    )
    return {"token": token, "expires_at": iso(expires)}


def login(username: str, password: str, ip: str = "", ua: str = "") -> dict | None:
    user = db.query_one("SELECT * FROM users WHERE username = ?", (username,))
    if not user or not verify_password(password, user["password_hash"]):
        return None
    sess = create_session(user["id"], ip, ua)
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (iso(now_utc()), user["id"]))
    return {
        **sess,
        "user": {"id": user["id"], "username": user["username"], "role": user["role"],
                 "must_change": bool(user["must_change"])},
    }


def current_user(token: str | None) -> dict | None:
    if not token:
        return None
    row = db.query_one(
        "SELECT s.expires_at, u.id, u.username, u.role, u.must_change "
        "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
        (token,),
    )
    if not row:
        return None
    if row["expires_at"] < iso(now_utc()):
        db.execute("DELETE FROM sessions WHERE token = ?", (token,))
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "must_change": bool(row["must_change"])}


def logout(token: str | None) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE token = ?", (token,))


def change_password(user_id: int, old: str, new: str) -> tuple[bool, str]:
    user = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not user or not verify_password(old, user["password_hash"]):
        return False, "原密码不正确"
    if len(new) < 8:
        return False, "新密码至少 8 位"
    db.execute(
        "UPDATE users SET password_hash = ?, must_change = 0 WHERE id = ?",
        (hash_password(new), user_id),
    )
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    path = os.path.join(db.DATA_DIR, "初始密码.txt")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "电商中台管理员账号\n"
                "--------------------\n"
                f"用户名：{user['username']}\n"
                f"密码：{new}\n\n"
                "此文件在「设置 → 修改密码」后会同步更新。\n"
            )
    except OSError:
        pass
    return True, "密码已更新，请重新登录"


def cleanup_sessions() -> None:
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (iso(now_utc()),))
