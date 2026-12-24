# app/routers/users.py
from io import BytesIO
from pathlib import Path
import sqlite3
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import KYC_DIR, MAX_UPLOAD_BYTES
from app.database import get_db
from app.dependencies import get_current_user

router = APIRouter(prefix="/api/users", tags=["users"])

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_SIDE = 8000
MAX_IMAGE_PIXELS = 25_000_000  # 25 megapiksel
MAX_OUTPUT_SIDE = 1600
MAX_UPLOAD_MB_LABEL = f"{MAX_UPLOAD_BYTES / (1024 * 1024):g} MB"


async def _read_upload_bytes(upload: UploadFile, label: str) -> bytes:
    raw = await upload.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File {label} tidak boleh kosong",
        )
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Ukuran file {label} maksimal {MAX_UPLOAD_MB_LABEL}",
        )
    return raw


def _normalize_to_rgb(img: Image.Image) -> Image.Image:
    transposed = ImageOps.exif_transpose(img)
    source = transposed if transposed is not None else img

    try:
        has_alpha = source.mode in ("RGBA", "LA") or (
            source.mode == "P" and "transparency" in source.info
        )
        if has_alpha:
            with source.convert("RGBA") as rgba:
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                return background
        if source.mode != "RGB":
            return source.convert("RGB")
        return source.copy()
    finally:
        if source is not img:
            source.close()


def _save_sanitized_image(raw: bytes, user_id: int, label: str) -> Path:
    try:
        with Image.open(BytesIO(raw)) as img:
            if img.format not in ALLOWED_FORMATS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Format {label} harus JPG, PNG, atau WEBP",
                )
            if (
                img.width <= 0
                or img.height <= 0
                or img.width > MAX_IMAGE_SIDE
                or img.height > MAX_IMAGE_SIDE
                or img.width * img.height > MAX_IMAGE_PIXELS
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Resolusi gambar {label} tidak valid atau terlalu besar",
                )

            with _normalize_to_rgb(img) as normalized:
                normalized.thumbnail((MAX_OUTPUT_SIDE, MAX_OUTPUT_SIDE))
                output = BytesIO()
                normalized.save(output, format="JPEG", quality=85, optimize=True)
                jpeg_bytes = output.getvalue()
    except Image.DecompressionBombError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Resolusi gambar {label} terlalu besar",
        ) from err
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File {label} korup atau bukan gambar yang valid",
        ) from err

    kyc_root = KYC_DIR.resolve()
    kyc_root.mkdir(parents=True, exist_ok=True)
    filename = f"{user_id}_{label}_{uuid.uuid4().hex}.jpg"
    target = (kyc_root / filename).resolve()
    if kyc_root not in target.parents:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Path penyimpanan KYC tidak valid",
        )

    try:
        target.write_bytes(jpeg_bytes)
    except OSError:
        target.unlink(missing_ok=True)
        raise

    return target


def _cleanup_files(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _has_blocking_kyc(db: sqlite3.Connection, user_id: int) -> bool:
    row = db.execute(
        """
        SELECT 1
        FROM kyc_verifications
        WHERE user_id = ? AND status IN ('pending', 'approved')
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    return row is not None


def _insert_kyc_atomic(
    db: sqlite3.Connection,
    user_id: int,
    ktp_filename: str,
    selfie_filename: str,
) -> None:
    try:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if _has_blocking_kyc(db, user_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="KYC sudah diajukan atau sudah disetujui",
            )
        db.execute(
            """
            INSERT INTO kyc_verifications (user_id, ktp_filename, selfie_filename)
            VALUES (?, ?, ?)
            """,
            (user_id, ktp_filename, selfie_filename),
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except sqlite3.OperationalError as err:
        db.rollback()
        if "locked" in str(err).lower() or "busy" in str(err).lower():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database sedang sibuk, silakan coba beberapa saat lagi",
            ) from err
        raise
    except sqlite3.Error:
        db.rollback()
        raise


@router.post("/verify-kyc", status_code=status.HTTP_201_CREATED)
async def upload_kyc(
    ktp: Annotated[UploadFile, File(...)],
    selfie: Annotated[UploadFile, File(...)],
    current_user: Annotated[dict, Depends(get_current_user)],
    db: Annotated[sqlite3.Connection, Depends(get_db)],
):
    saved_paths: list[Path] = []
    committed = False
    user_id: int = current_user["id"]

    try:
        if current_user["tier"] >= 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Akun Anda sudah terverifikasi atau memiliki akses lebih tinggi",
            )

        if await run_in_threadpool(_has_blocking_kyc, db, user_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="KYC sudah diajukan atau sudah disetujui",
            )

        ktp_raw = await _read_upload_bytes(ktp, "ktp")
        selfie_raw = await _read_upload_bytes(selfie, "selfie")

        ktp_path = await run_in_threadpool(_save_sanitized_image, ktp_raw, user_id, "ktp")
        saved_paths.append(ktp_path)

        selfie_path = await run_in_threadpool(
            _save_sanitized_image, selfie_raw, user_id, "selfie"
        )
        saved_paths.append(selfie_path)

        await run_in_threadpool(
            _insert_kyc_atomic, db, user_id, ktp_path.name, selfie_path.name
        )
        committed = True
        return {"message": "Dokumen KYC berhasil diunggah. Menunggu persetujuan Admin."}
    finally:
        if not committed:
            await run_in_threadpool(_cleanup_files, saved_paths)
        await ktp.close()
        await selfie.close()