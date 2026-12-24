# Bagian atas admin/app.py (ganti impor & fungsi get_db lama)
from pathlib import Path
import sys
import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.auth import verify_password
from app.config import KYC_DIR
from app.database import db_session

KYC_ROOT = KYC_DIR.resolve()


def safe_kyc_path(filename: str) -> Path | None:
    if not filename or Path(filename).name != filename:
        return None
    target = (KYC_ROOT / filename).resolve()
    if KYC_ROOT not in target.parents or not target.is_file():
        return None
    return target