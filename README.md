# gmn-bronze-promas (T03 — GMN Data Mart)

Pipeline terjadwal (cron di server Middleware) untuk menarik tabel Data Mart PROMAS dari
MySQL Production ke PostgreSQL `datamart_dev`, schema `bronze_promas`, dengan metode
full daily snapshot. Data disalin mentah tanpa transformasi bisnis; kolom tambahan hanya
tanggal snapshot dan batch ID.

> Status: **Tahap 2 (Database Connection)**. Modul koneksi MySQL dan PostgreSQL sudah ada.
> Belum ada pembuatan tabel, penarikan data, atau pipeline.

## Prasyarat
- Python 3.10 atau lebih baru

## Setup

### Windows PowerShell
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# Jika aktivasi diblokir: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env dan isi credential (jangan commit)
```

### Ubuntu
```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
# Edit .env dan isi credential (jangan commit)
```

## Menjalankan test
Unit test memakai mock dan tidak menghubungi database.
```bash
pytest
```

## Cek koneksi (membutuhkan `.env` terisi)
Hanya menjalankan SELECT, SHOW GRANTS, dan SET SESSION. Tidak menulis ke source maupun target.
```bash
python -m scripts.check_connections              # MySQL dan PostgreSQL
python -m scripts.check_connections --mysql
python -m scripts.check_connections --postgres
```
Exit code: `0` semua OK, `1` error koneksi/konfigurasi, `2` koneksi OK tetapi belum memenuhi
syarat (akun MySQL belum terbukti read-only, atau privilege USAGE/CREATE schema kurang).
Jika akun MySQL tidak terbukti read-only, penarikan data harus dihentikan sampai PIC mengonfirmasi.

## Struktur dan fungsi

| Path | Fungsi |
|---|---|
| `config/settings.py` | Memuat konfigurasi dari environment variable (`.env`). Password tidak ikut tercetak. |
| `config/tables.yaml` | Mapping tabel MySQL → PostgreSQL. Kosong sampai mapping direview. |
| `database/mysql.py` | Koneksi MySQL source: SELECT 1, verifikasi database, SHOW GRANTS, deteksi privilege write. |
| `database/postgresql.py` | Koneksi PostgreSQL target: SELECT 1, verifikasi database dan schema, privilege USAGE/CREATE, daftar tabel. |
| `database/errors.py` | Kategori error koneksi dengan pesan tetap (tanpa credential). |
| `scripts/check_connections.py` | CLI untuk menjalankan cek koneksi kedua database. |
| `extractors/mysql_extractor.py` | Penarikan data per batch dari MySQL. Placeholder. |
| `services/pipeline.py` | Orkestrasi pipeline per tanggal snapshot. Placeholder. |
| `services/loader.py` | Pemuatan data ke bronze_promas. Placeholder. |
| `services/validation.py` | Validasi row count, SUM, dan sampel acak. Placeholder. |
| `scripts/profile_mysql.py` | Profiling metadata MySQL (read-only). Placeholder. |
| `sql/` | DDL/SQL PostgreSQL hasil mapping yang sudah direview. |
| `utils/logger.py` | Setup logging (console + file harian, rotasi 30 hari). |
| `utils/retry.py` | Decorator retry (tenacity), default 3 kali jeda 300 detik. |
| `tests/` | Unit test (pytest). |
| `reports/` | Laporan internal hasil profiling. Tidak masuk Git. |
| `logs/` | File log. Tidak masuk Git. |
| `main.py` | Entry point untuk cron. Saat ini `NotImplementedError`. |
| `requirements.txt` | Dependensi Python. |
| `.env.example` | Template environment variable tanpa credential. |
| `.gitignore` | Mengecualikan `.env`, `.venv`, `logs/`, `reports/`, cache Python. |

## Keamanan
- Credential hanya lewat `.env` / environment variable, tidak boleh ada di kode atau log.
- Source MySQL hanya boleh dibaca (tanpa INSERT/UPDATE/DELETE/DDL/explicit lock).
- Pipeline hanya boleh menyentuh schema `bronze_promas`.
