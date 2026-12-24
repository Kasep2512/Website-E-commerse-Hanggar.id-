# app/dependencies.py
import sqlite3
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from app.config import SECRET_KEY, ALGORITHM
from app.database import get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("id")
        token_version = payload.get("tv")
        if user_id is None or token_version is None:
            raise HTTPException(status_code=401, detail="Token tidak valid")
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Sesi telah berakhir, silakan login kembali")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token tidak valid")

    db_user = db.execute(
        "SELECT id, tier_id, is_active, token_version FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if not db_user or db_user["is_active"] != 1 or db_user["token_version"] != token_version:
        raise HTTPException(status_code=401, detail="Sesi tidak valid atau akun dinonaktifkan")

    return {"id": db_user["id"], "tier": db_user["tier_id"]}


def require_tier_1(current_user: dict = Depends(get_current_user)):
    if current_user["tier"] < 2:
        raise HTTPException(status_code=403, detail="Akses ditolak: Wajib verifikasi KYC Penjual")
    return current_user


def require_admin(current_user: dict = Depends(get_current_user)):
    if current_user["tier"] != 4:
        raise HTTPException(status_code=403, detail="Akses ditolak: Khusus Administrator")
    return current_user