"""PC-01・16・19・20 用の管理者認証とアカウント操作。"""

import re
import secrets
from threading import Lock
from time import monotonic

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StrictBool

from .db import AndroidInspectionDB, sha256_hex, utc_now_iso


class Login(BaseModel):
    email: str
    password: SecretStr


class UserEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str
    email: str
    is_active: StrictBool


class UserCreate(UserEdit):
    password: SecretStr


class StatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: StrictBool


COOKIE = "pc_admin"
COOKIE_PATH = "/api/android/users"
SESSION_SECONDS = 3600
HASHER = PasswordHasher()


def _same_origin(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    origin = request.headers.get("origin")
    expected_origins = {f"{request.url.scheme}://{request.url.netloc}"}
    fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    fwd_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if fwd_proto and fwd_host:
        expected_origins.add(f"{fwd_proto}://{fwd_host}")
    if (origin and origin not in expected_origins) or (
        request.headers.get("sec-fetch-site") not in (None, "same-origin", "none")
    ):
        raise HTTPException(403, "PC画面から操作してください。")


def _invalid(field: str, message: str):
    raise HTTPException(422, {"field": field, "message": message})


def _local_setup(request: Request) -> bool:
    return (request.client is not None and request.client.host in ("127.0.0.1", "::1")
            and request.url.hostname in ("localhost", "127.0.0.1", "::1"))


def _profile(body: UserEdit):
    name = body.display_name.strip()
    email = body.email.strip().lower()
    if not name or len(name) > 100:
        _invalid("display_name", "氏名は1〜100文字で入力してください。")
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", email):
        _invalid("email", "メールアドレスを正しく入力してください。")
    return name, email


def create_users_router(db: AndroidInspectionDB) -> APIRouter:
    router = APIRouter(prefix="/users", dependencies=[Depends(_same_origin)])
    sessions = {}
    lock = Lock()

    def sign_in(response, user_id):
        token = secrets.token_urlsafe(32)
        with lock:
            for key, (_, deadline) in list(sessions.items()):
                if deadline <= monotonic():
                    sessions.pop(key)
            sessions[token] = (user_id, monotonic() + SESSION_SECONDS)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                            samesite="strict", path=COOKIE_PATH)

    def admin(conn, request):
        with lock:
            user_id, deadline = sessions.get(request.cookies.get(COOKIE), (None, 0))
        if deadline > monotonic() and conn.execute(
            "SELECT id FROM accounts WHERE id=? AND is_active=1 AND role='ADMIN'", (user_id,)
        ).fetchone():
            return user_id
        raise HTTPException(401, "管理者としてログインしてください。")

    def lock_accounts(conn):
        # 初回登録の競合と、最後の管理者が同時操作で停止されることを防ぐ。
        if not db.database_url:
            conn.execute("BEGIN IMMEDIATE")
        suffix = " FOR UPDATE" if db.database_url else ""
        return conn.execute("SELECT id, role, is_active, display_name FROM accounts ORDER BY id" + suffix).fetchall()

    @router.get("/setup")
    def setup(request: Request):
        # ログイン画面には、初回登録できるかどうかだけを返す。
        if not _local_setup(request):
            return {"initial": False}
        with db.connect() as conn:
            return {"initial": conn.execute("SELECT id FROM accounts LIMIT 1").fetchone() is None}

    @router.get("")
    def users(request: Request):
        with db.connect() as conn:
            if not conn.execute("SELECT id FROM accounts LIMIT 1").fetchone():
                return {"initial": True, "users": [], "logs": [], "current_id": None}
            actor = admin(conn, request)
            people = conn.execute("""
                SELECT id, display_name, email_normalized AS email, role, is_active, last_login_at
                FROM accounts ORDER BY id
            """).fetchall()
            logs = conn.execute("""
                SELECT l.occurred_at, a.display_name, l.actor_type, l.action_code, l.outcome,
                       CASE WHEN l.target_type='accounts' THEN l.detail END AS account_action
                FROM audit_logs l LEFT JOIN accounts a ON a.id=l.actor_id
                ORDER BY l.occurred_at DESC, l.id DESC LIMIT 100
            """).fetchall()
        return {"initial": False, "users": [dict(r) for r in people],
                "logs": [dict(r) for r in logs], "current_id": actor}

    @router.post("/login")
    def login(body: Login, response: Response):
        password = body.password.get_secret_value()
        with db.connect() as conn:
            user = conn.execute("""
                SELECT id, display_name, password_hash FROM accounts
                WHERE email_normalized=? AND role='ADMIN' AND is_active=1
            """, (body.email.strip().lower(),)).fetchone()
            valid = False
            if user and 0 < len(password) <= 256:
                stored = user["password_hash"]
                if not db.database_url and re.fullmatch("[a-f0-9]{64}", stored):
                    # 開発用SQLiteの旧デモアカウントだけ、初回ログイン時に移行する。
                    valid = secrets.compare_digest(sha256_hex(password), stored)
                    if valid:
                        conn.execute("UPDATE accounts SET password_hash=? WHERE id=?", (HASHER.hash(password), user["id"]))
                else:
                    try:
                        valid = HASHER.verify(stored, password)
                    except (InvalidHashError, VerificationError):
                        pass
            if not valid:
                raise HTTPException(401, "メールアドレスとパスワード、管理者の有効状態を確認してください。")
            actor = user["id"]
            conn.execute("UPDATE accounts SET last_login_at=? WHERE id=?", (utc_now_iso(), actor))
            db._log_audit(conn, actor, "STAFF", "LOGIN", "accounts", actor, "SUCCESS", "ログインした")
        sign_in(response, actor)
        return {"id": actor, "display_name": user["display_name"]}

    @router.post("/logout")
    def logout(request: Request, response: Response):
        with lock:
            sessions.pop(request.cookies.get(COOKIE), None)
        response.delete_cookie(COOKIE, path=COOKIE_PATH)
        return {"ok": True}

    @router.post("", status_code=201)
    def create(body: UserCreate, request: Request, response: Response):
        name, email = _profile(body)
        password = body.password.get_secret_value()
        if not 8 <= len(password) <= 256 or not password.strip():
            _invalid("password", "初期パスワードは8〜256文字で入力してください。")
        with db.connect() as conn:
            initial = not lock_accounts(conn)
            if initial:
                if not _local_setup(request):
                    raise HTTPException(403, "初回登録はこのPCの localhost から行ってください。")
                if not body.is_active:
                    _invalid("is_active", "最初の管理者は有効にしてください。")
            else:
                actor = admin(conn, request)
            if conn.execute("SELECT id FROM accounts WHERE email_normalized=?", (email,)).fetchone():
                _invalid("email", "このメールアドレスは登録済みです。")
            now = utc_now_iso()
            cur = conn.execute("""
                INSERT INTO accounts(role,display_name,email_normalized,password_hash,is_active,created_at,last_login_at)
                VALUES ('ADMIN',?,?,?,?,?,?)
            """, (name, email, HASHER.hash(password), body.is_active, now, now if initial else None))
            user_id = cur.lastrowid
            db._log_audit(conn, user_id if initial else actor, "STAFF", "USER_CREATED", "accounts",
                          user_id, "SUCCESS", name + "を追加した")
        if initial:
            sign_in(response, user_id)
        return {"id": user_id}

    @router.patch("/{user_id}")
    def update(user_id: int, body: UserEdit | StatusChange, request: Request):
        with db.connect() as conn:
            people = lock_accounts(conn)
            actor = admin(conn, request)
            target = next((person for person in people if person["id"] == user_id), None)
            if not target:
                raise HTTPException(404, "ユーザーが見つかりません。")
            if not body.is_active and not any(
                p["id"] != user_id and p["role"] == "ADMIN" and p["is_active"] for p in people
            ):
                _invalid("is_active", "最後の有効な管理者は停止できません。")
            name = target["display_name"]
            if isinstance(body, UserEdit):
                name, email = _profile(body)
                if conn.execute("SELECT id FROM accounts WHERE email_normalized=? AND id<>?", (email, user_id)).fetchone():
                    _invalid("email", "このメールアドレスは登録済みです。")
                conn.execute("UPDATE accounts SET display_name=?, email_normalized=? WHERE id=?", (name, email, user_id))
            conn.execute("UPDATE accounts SET is_active=? WHERE id=?", (body.is_active, user_id))
            if bool(target["is_active"]) != body.is_active:
                code, action = ("USER_RESUMED", "の利用を再開した") if body.is_active else ("USER_STOPPED", "を停止した")
            else:
                code, action = "USER_EDITED", "を編集した"
            db._log_audit(conn, actor, "STAFF", code, "accounts", user_id, "SUCCESS", name + action)
        if not body.is_active:
            with lock:
                for key, (owner, _) in list(sessions.items()):
                    if owner == user_id:
                        sessions.pop(key)
        return {"id": user_id}

    return router
