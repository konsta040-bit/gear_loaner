# TT-kamerat gear booking

Members-only gear reservations for Tampereen Teekkarikamerat, replacing the
Google Calendar. The public site stays at
[ttkamerat.fi](https://www.ttkamerat.fi/); this app will run at
`gear.ttkamerat.fi` and be linked from it.

**Status:** project scaffold (Django + PostgreSQL + Docker Compose + CI), gear
inventory, **member access** (invite links, terms, permissions) and **booking
rules** (per-unit overlaps, EVENT / ALL group bookings that stay in sync with
inventory). Member booking UI lives at `/bookings/` (date-first flow, edit, cancel, pickup checklist).

## Local development (no server needed)

Requires Python 3.12+. With no environment variables set, the project uses
a local SQLite file, so this works on a laptop:

```powershell
# PowerShell (Windows)
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py import_gear data\gear_seed.csv
python manage.py createsuperuser
python manage.py runserver
```

Then open <http://127.0.0.1:8000/> (home) and
<http://127.0.0.1:8000/admin/> (gear inventory admin).

On Linux/macOS use `python3 -m venv .venv` and `.venv/bin/activate`.

Run the checks:

```powershell
python manage.py check
python manage.py test
python manage.py import_gear data\gear_seed.csv --dry-run
```

## Configuration

Settings read environment variables (see `.env.example`):

| Variable | Meaning |
|---|---|
| `DJANGO_SECRET_KEY` | Required when `DJANGO_DEBUG=False` |
| `DJANGO_DEBUG` | `True`/`False` (local default `True`) |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Comma-separated `https://…` origins |
| `DJANGO_TIME_ZONE` | Default `Europe/Helsinki` |
| `GEAR_TEAM_TELEGRAM_HANDLE` | Shown on pickup problem reports (default `@ttkamerat_gear`) |
| `DATABASE_URL` | Optional full PostgreSQL URL; overrides the below |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_HOST` / `POSTGRES_PORT` | Set `POSTGRES_DB` to switch from SQLite to PostgreSQL |

## Gear inventory

- **Category** — e.g. Bodies, Lenses - primes, Lighting.
- **GearModel** — e.g. `Canon EOS R6 + EF-RF adapter`.
- **GearUnit** — one physical item, labelled `Canon EOS R6 #1`, `#2`, … on
  the real gear. Each unit is tagged **EVENT GEAR** or **NON-EVENT GEAR**
  (the tag is per unit: the four Canon 6D bodies are #1–#2 event, #3–#4
  non-event) and has a status: loanable, not loanable (e.g. the Sigma
  70mm macro kept for film scanning), out of service, or retired.
  Retiring keeps the unit and its history; unit numbers are never reused.
- **ConditionReport** — a note in a unit's history (title, details,
  severity, who reported it, whether resolved). Pickup problem reports
  will create these in the booking step.

Admins manage all of the above at `/admin/` (bulk actions for re-tagging
units and changing status are on the unit list). Booking-related effects
(showing affected bookings when a booked unit goes out of service, new
units joining upcoming group bookings) arrive with the booking step.

### Importing gear from CSV

`data/gear_seed.csv` is the reviewed import of the current gear list —
one row per physical unit, which doubles as the labelling checklist.
Rows marked `REVIEW:` in `condition_notes` (flash-stand sub-lists, kit
items counted as one unit, page typos) need a board decision before the
labels are printed.

```powershell
python manage.py import_gear data\gear_seed.csv --dry-run
python manage.py import_gear data\gear_seed.csv
```

CSV columns: `category, model_name, unit_number, tag, status,
serial_number, condition_notes, location, label`. Required:
`category`, `model_name`, `tag` (`EVENT GEAR` / `NON-EVENT GEAR`).
Blank `unit_number` gets the next number above the highest used for that
model. Re-importing updates rows in place; any bad row aborts the whole
import. See the command's docstring (`gear/management/commands/import_gear.py`)
for the full rules.

## Production deployment (Hetzner + Docker Compose + HTTPS)

The production stack in `compose.yaml` runs three containers:
- **`caddy`** — terminates HTTPS on ports 80/443 (automatic Let's Encrypt
  certificate via `Caddyfile`) and reverse-proxies to `app`.
- **`app`** — runs `manage.py migrate` on start (`docker/entrypoint.sh`),
  then Gunicorn (WhiteNoise serves static files; no separate static server).
- **`db`** — PostgreSQL 17 with a health check and persistent `pgdata` volume.

### 1. Provision the Hetzner server

1. In Hetzner Cloud Console, create a server:
   - **Location:** Helsinki (`hel1`)
   - **Image:** Ubuntu 24.04 LTS
   - **Type:** `CX22` (2 vCPU, 4 GB RAM) — plenty for a club app
   - **SSH keys:** add the SSH public keys of **at least two** club admins
   - **Backups:** enable Hetzner automated server backups (optional extra
     safety net on top of the database backups below)
2. Create a Hetzner Cloud Firewall and attach it to the server:
   - Inbound TCP **22** (SSH)
   - Inbound TCP **80** (HTTP — needed for Let's Encrypt HTTP-01 and redirect)
   - Inbound TCP **443** (HTTPS)
   - Inbound UDP **443** (HTTP/3, optional)
   - Block everything else inbound; allow all outbound.

### 2. Point DNS to the server

In the `ttkamerat.fi` DNS settings, add:
- `A` record: `gear.ttkamerat.fi` → `<server IPv4>`
- `AAAA` record: `gear.ttkamerat.fi` → `<server IPv6>` (if IPv6 is enabled)

Wait until `dig +short gear.ttkamerat.fi` returns the server IP before
starting Caddy so the initial TLS certificate succeeds immediately.

### 3. Prepare the server

SSH into the server and create a non-root deploy user, enable `ufw`, and
install Docker Engine + the Compose plugin:

```bash
ssh root@<server-ip>

# Update packages and install Docker from Docker's official apt repo
apt update && apt upgrade -y
apt install -y ca-certificates curl gnupg ufw
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  > /etc/apt/sources.list.d/docker.list
apt update
apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# Basic host firewall (in addition to Hetzner Firewall)
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# Optional: disable password SSH login once key login is verified
# sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
# systemctl reload ssh
```

### 4. Clone, configure `.env`, and start

```bash
mkdir -p /opt/ttk_gear
cd /opt/ttk_gear
git clone <repository-url> .

cp .env.example .env
chmod 600 .env
```

Generate strong random secrets for `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(50))'
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Edit `/opt/ttk_gear/.env` and set:
- `DJANGO_SECRET_KEY` — first generated secret
- `DJANGO_DEBUG=False`
- `DJANGO_ALLOWED_HOSTS=gear.ttkamerat.fi`
- `DJANGO_CSRF_TRUSTED_ORIGINS=https://gear.ttkamerat.fi`
- `GEAR_TEAM_TELEGRAM_HANDLE=@ttkamerat_gear` (or the club's gear handle)
- `POSTGRES_PASSWORD` — second generated secret
- `SITE_ADDRESS=gear.ttkamerat.fi`

Start the stack:

```bash
docker compose up -d --build
docker compose logs -f caddy app
```

Caddy will automatically obtain a Let's Encrypt certificate for
`gear.ttkamerat.fi` and renew it before expiry (stored in the `caddy_data`
volume). Verify HTTPS works:

```bash
curl -I https://gear.ttkamerat.fi/health/
```

### 5. Initial data and admin accounts

```bash
# Import the reviewed gear inventory
docker compose exec app python manage.py import_gear data/gear_seed.csv --dry-run
docker compose exec app python manage.py import_gear data/gear_seed.csv

# Create at least two superuser accounts (for board continuity)
docker compose exec app python manage.py createsuperuser
```

Log in at `https://gear.ttkamerat.fi/admin/` and add a link to
`https://gear.ttkamerat.fi` from the Ghost site at `ttkamerat.fi`.

### 6. Updating the app

```bash
cd /opt/ttk_gear
git pull
docker compose up -d --build
docker compose logs --tail=50 app
```

Migrations run automatically on container start.

## Backups and restore

### Daily automated PostgreSQL backups

Create `/opt/ttk_gear/backup.sh` on the server (keeps 30 days of compressed
SQL dumps in `/var/backups/ttk_gear`):

```bash
mkdir -p /var/backups/ttk_gear
chmod 700 /var/backups/ttk_gear

cat <<'EOF' > /opt/ttk_gear/backup.sh
#!/bin/bash
set -euo pipefail

BACKUP_DIR="/var/backups/ttk_gear"
STAMP="$(date +%Y-%m-%d_%H%M%S)"
cd /opt/ttk_gear

# Load POSTGRES_USER and POSTGRES_DB from .env
set -a
source .env
set +a

docker compose exec -T db pg_dump -U "${POSTGRES_USER:-ttk_gear}" "${POSTGRES_DB:-ttk_gear}" \
  | gzip > "${BACKUP_DIR}/db_${STAMP}.sql.gz"

# Remove backups older than 30 days
find "${BACKUP_DIR}" -name 'db_*.sql.gz' -mtime +30 -delete
EOF
chmod 700 /opt/ttk_gear/backup.sh
```

Test it once, then schedule it daily at 03:30 via `crontab -e`:

```cron
30 3 * * * /opt/ttk_gear/backup.sh >> /var/log/ttk_gear_backup.log 2>&1
```

For off-site protection, either enable Hetzner Cloud Backups (weekly/daily
full-server snapshots) or sync `/var/backups/ttk_gear` to a Hetzner Storage
Box / another club-controlled host with `rsync` or `rclone`.

### Restoring from a backup

```bash
cd /opt/ttk_gear
set -a; source .env; set +a

# Stop the app so nothing writes during restore
docker compose stop app

# Drop and recreate the database, then restore
docker compose exec -T db psql -U "${POSTGRES_USER:-ttk_gear}" -d postgres \
  -c "DROP DATABASE IF EXISTS ${POSTGRES_DB:-ttk_gear};" \
  -c "CREATE DATABASE ${POSTGRES_DB:-ttk_gear} OWNER ${POSTGRES_USER:-ttk_gear};"
gunzip -c /var/backups/ttk_gear/db_YYYY-MM-DD_HHMMSS.sql.gz \
  | docker compose exec -T db psql -U "${POSTGRES_USER:-ttk_gear}" -d "${POSTGRES_DB:-ttk_gear}"

docker compose start app
```

Test a restore at least once before going live (and once per board term).

## Club handover checklist

When handing over to a new board / gear team:

1. **Accounts & access (keep at least two admins at all times):**
   - Hetzner Cloud project: add incoming admins, remove outgoing ones, verify
     billing/payment method is on the club account (not a personal card).
   - `ttkamerat.fi` DNS & registrar: confirm incoming admins can manage
     `gear.ttkamerat.fi` records.
   - Git repository: grant admin/write access to incoming maintainers.
   - SSH access: add incoming admins' SSH keys to `~/.ssh/authorized_keys` on
     the server and remove outgoing keys.
   - Django `/admin/`: create superuser accounts for incoming admins; demote
     or deactivate outgoing admins after handover.
2. **Secrets & configuration:**
   - `/opt/ttk_gear/.env` holds `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`.
     Never commit it to Git; rotate secrets if an outgoing admin's machine is
     compromised.
3. **Day-to-day operations:**
   - **Add a member:** `/admin/` → Users → Add user + Member profile (check
     membership, terms, EVENT/ALL permissions) → Actions → **Generate invite
     link** → send via Telegram.
   - **Reset a password:** `/admin/` → Users → select member → Actions →
     **Generate password reset link** → send via Telegram.
   - **Deactivate a member:** uncheck `is_active_member` on their profile and
     review/cancel their future bookings shown on the member page.
   - **Take gear out of service:** change unit status in `/admin/` → Gear
     units, and reassign any affected bookings.
   - **Check backups & logs:** verify `/var/backups/ttk_gear/` has recent
     non-empty `.sql.gz` files and `docker compose ps` shows `db`, `app`, and
     `caddy` all running.
4. **Data retention:**
   - Follow the club's chosen retention period for old bookings and inactive
     member records (long enough for unit damage history to remain useful).

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs on every push/PR against
a real PostgreSQL service: `manage.py check`, migration completeness,
the test suite, and a dry-run import of `data/gear_seed.csv`.

## Members and access

- Admins create a **User** + **Member profile** in `/admin/` (stacked inline on
  the user). Mark **Club membership**, optionally record **terms accepted**, and
  toggle **EVENT GEAR** / **ALL GEAR** booking permissions per member.
- **Actions → Generate invite link** copies a one-time URL to send on Telegram;
  the member sets a password, accepts terms if needed, and is signed in.
- **Generate password reset link** works the same way for forgotten passwords.
- Deactivating a member (`is_active_member`) ends access; future booking
  cleanup is visible in admin (booking list on the member).

Public routes: `/members/login/`, `/members/invite/<token>/`,
`/members/reset/<token>/`. Everything else (except `/`, `/health/`, static) requires a
complete member profile.

## Booking rules (backend)

- **`bookings.services`** creates individual, EVENT GEAR and ALL GEAR bookings,
  checks half-open time overlaps (`[pickup, return)` — back-to-back is OK),
  and expands group bookings when gear is added or re-tagged.
- **PostgreSQL** adds a `btree_gist` EXCLUDE constraint on `BookingLine` so two
  simultaneous requests cannot double-book a unit; SQLite (local only) uses the
  same checks in Python.
- Tests live in `bookings/tests/` (overlaps, group sync, partial EVENT bookings).

## Layout

```
config/            project settings, URLs, WSGI/ASGI
gear/              inventory models, admin, CSV import command, tests
members/           profiles, invite tokens, login middleware, tests
bookings/          bookings/lines, services, signals, tests
templates/         server-rendered pages (home, member auth)
data/gear_seed.csv reviewed gear list, one row per unit
compose.yaml       db + app + Caddy
Dockerfile         app image
Caddyfile          HTTPS / reverse-proxy config
```
