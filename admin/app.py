# admin/app.py
from pathlib import Path
import sqlite3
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


def clear_admin_session() -> None:
    st.session_state.pop("admin_id", None)
    st.session_state.pop("admin_name", None)


st.set_page_config(page_title="Admin Hanggar.id", layout="wide")
st.title("Panel Admin Hanggar.id")

# --- SISTEM LOGIN ADMIN ---
if "admin_id" not in st.session_state:
    st.subheader("Login Administrator")
    email = st.text_input("Email")
    password = st.text_input("Password", type="password")

    if st.button("Masuk"):
        clean_email = email.strip().lower()
        login_success = False

        if not clean_email or not password:
            st.error("Email dan password wajib diisi.")
        else:
            try:
                with db_session() as conn:
                    user = conn.execute(
                        """
                        SELECT id, full_name, password_hash, tier_id, is_active
                        FROM users
                        WHERE LOWER(email) = ?
                        """,
                        (clean_email,),
                    ).fetchone()
            except sqlite3.Error as err:
                st.error(f"Gagal mengakses database: {err}")
                st.stop()

            if user and verify_password(user["password_hash"], password):
                if user["is_active"] != 1:
                    st.error("Akun sedang dinonaktifkan.")
                elif user["tier_id"] == 4:
                    st.session_state["admin_id"] = user["id"]
                    st.session_state["admin_name"] = user["full_name"]
                    login_success = True
                else:
                    st.error("Akses Ditolak: Anda bukan Admin.")
            else:
                st.error("Email atau password salah.")

        if login_success:
            st.rerun()

    st.stop()

# --- RE-VERIFIKASI SESI ADMIN DI SETIAP RERUN ---
try:
    with db_session() as conn:
        active_admin = conn.execute(
            "SELECT id, full_name, tier_id, is_active FROM users WHERE id = ?",
            (st.session_state["admin_id"],),
        ).fetchone()
except sqlite3.Error as err:
    st.error(f"Gagal memverifikasi sesi admin: {err}")
    st.stop()

if not active_admin or active_admin["is_active"] != 1 or active_admin["tier_id"] != 4:
    clear_admin_session()
    st.error("Sesi admin tidak lagi valid. Silakan login kembali.")
    st.stop()

header_col, logout_col = st.columns([5, 1])
header_col.caption(f"Masuk sebagai: {active_admin['full_name']}")
if logout_col.button("Logout"):
    clear_admin_session()
    st.rerun()

tab1, tab2 = st.tabs(["Antrean KYC", "Master Katalog"])

# --- TAB 1: MANAJEMEN KYC ---
with tab1:
    st.header("Antrean Verifikasi Penjual")

    flash = st.session_state.pop("kyc_flash", None)
    if flash:
        level, message = flash
        if level == "success":
            st.success(message)
        else:
            st.warning(message)

    rerun_needed = False
    try:
        with db_session() as conn:
            kyc_data = conn.execute(
                """
                SELECT k.id AS kyc_id, u.id AS user_id, u.email, u.full_name,
                       k.ktp_filename, k.selfie_filename
                FROM kyc_verifications k
                JOIN users u ON k.user_id = u.id
                WHERE k.status = 'pending'
                ORDER BY k.id ASC
                """
            ).fetchall()

            if not kyc_data:
                st.info("Tidak ada antrean KYC saat ini.")
            else:
                for row in kyc_data:
                    with st.expander(f"Pengajuan dari: {row['full_name']} ({row['email']})"):
                        col1, col2 = st.columns(2)
                        ktp_path = safe_kyc_path(row["ktp_filename"])
                        selfie_path = safe_kyc_path(row["selfie_filename"])

                        if ktp_path and selfie_path:
                            try:
                                col1.image(str(ktp_path), caption="Foto KTP", use_container_width=True)
                                col2.image(str(selfie_path), caption="Swafoto", use_container_width=True)
                            except (OSError, ValueError) as err:
                                st.error(f"Gagal memuat gambar: {err}")
                        else:
                            st.error("Path dokumen tidak valid atau file tidak ditemukan.")

                        col_btn1, col_btn2 = st.columns(2)
                        if col_btn1.button("Setujui", key=f"approve_{row['kyc_id']}"):
                            try:
                                if not conn.in_transaction:
                                    conn.execute("BEGIN IMMEDIATE")
                                cur = conn.execute(
                                    """
                                    UPDATE kyc_verifications
                                    SET status = 'approved'
                                    WHERE id = ? AND status = 'pending'
                                    """,
                                    (row["kyc_id"],),
                                )
                                if cur.rowcount == 1:
                                    conn.execute(
                                        """
                                        UPDATE users
                                        SET tier_id = 2
                                        WHERE id = ? AND tier_id < 2
                                        """,
                                        (row["user_id"],),
                                    )
                                    conn.commit()
                                    st.session_state["kyc_flash"] = ("success", "Pengajuan KYC disetujui.")
                                else:
                                    conn.rollback()
                                    st.session_state["kyc_flash"] = ("warning", "Pengajuan sudah diproses sebelumnya.")
                                rerun_needed = True
                                break
                            except sqlite3.Error as err:
                                conn.rollback()
                                st.error(f"Gagal menyetujui pengajuan: {err}")

                        if col_btn2.button("Tolak", key=f"reject_{row['kyc_id']}"):
                            try:
                                if not conn.in_transaction:
                                    conn.execute("BEGIN IMMEDIATE")
                                cur = conn.execute(
                                    """
                                    UPDATE kyc_verifications
                                    SET status = 'rejected'
                                    WHERE id = ? AND status = 'pending'
                                    """,
                                    (row["kyc_id"],),
                                )
                                if cur.rowcount == 1:
                                    conn.commit()
                                    st.session_state["kyc_flash"] = ("warning", "Pengajuan KYC ditolak.")
                                else:
                                    conn.rollback()
                                    st.session_state["kyc_flash"] = ("warning", "Pengajuan sudah diproses sebelumnya.")
                                rerun_needed = True
                                break
                            except sqlite3.Error as err:
                                conn.rollback()
                                st.error(f"Gagal menolak pengajuan: {err}")
    except sqlite3.Error as err:
        st.error(f"Gagal memuat antrean KYC: {err}")

    if rerun_needed:
        st.rerun()

# --- TAB 2: MANAJEMEN KATALOG ---
with tab2:
    st.header("Master Katalog Gundam")

    with st.form("form_tambah_katalog"):
        st.subheader("Tambah Produk Baru")
        c1, c2 = st.columns(2)
        nama = c1.text_input("Nama (ex: RX-78-2 Gundam)")
        seri = c2.text_input("Seri (ex: Mobile Suit Gundam)")
        grade = c1.selectbox("Grade", ["HG", "RG", "MG", "PG", "SD", "Lainnya"])
        skala = c2.selectbox("Skala", ["1/144", "1/100", "1/60", "Non-scale"])
        msrp = st.number_input("Harga Rilis (MSRP JPY)", min_value=0, step=100)

        if st.form_submit_button("Simpan ke Katalog"):
            nama_clean = nama.strip()
            seri_clean = seri.strip()
            if nama_clean and seri_clean:
                try:
                    with db_session() as conn:
                        conn.execute(
                            """
                            INSERT INTO catalog_products (name, series, grade, scale, msrp_jpy)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (nama_clean, seri_clean, grade, skala, int(msrp)),
                        )
                        conn.commit()
                    st.success("Produk berhasil ditambahkan!")
                except sqlite3.Error as err:
                    st.error(f"Gagal menyimpan produk: {err}")
            else:
                st.error("Nama dan Seri wajib diisi.")

    st.divider()
    st.subheader("Daftar Katalog Saat Ini")
    try:
        with db_session() as conn:
            rows = conn.execute(
                """
                SELECT id, name, series, grade, scale, msrp_jpy
                FROM catalog_products
                ORDER BY id DESC
                """
            ).fetchall()
        columns = ["id", "name", "series", "grade", "scale", "msrp_jpy"]
        df_katalog = pd.DataFrame([dict(row) for row in rows], columns=columns)
        st.dataframe(df_katalog, use_container_width=True)
    except sqlite3.Error as err:
        st.error(f"Gagal memuat daftar katalog: {err}")