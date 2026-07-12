# Deploying job-alert-bot to a Debian VPS

Assumes a Debian host with `python3` and `python3-pip` (or `python3-venv`)
available, and root SSH access. Adjust paths/user if you don't want to run
as root.

## 1. Copy the code

From your local machine, in this repo's parent directory:

```bash
scp -r job-alert-bot root@YOUR_VPS_IP:/root/job-alert-bot
```

Or, if you prefer git:

```bash
ssh root@YOUR_VPS_IP
git clone <your-repo-url> /root/job-alert-bot
```

## 2. Install dependencies

```bash
ssh root@YOUR_VPS_IP
cd /root/job-alert-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If you use a venv, update `ExecStart` in `job-alert-bot.service` to point at
`/root/job-alert-bot/.venv/bin/python3` instead of `/usr/bin/python3`.

## 3. Configure secrets

```bash
cp .env.example .env
nano .env   # fill in USAJOBS_EMAIL, USAJOBS_API_KEY, ADZUNA_APP_ID, etc.
```

Note: `systemd`'s `EnvironmentFile=` directive (used by the service unit)
requires plain `KEY=value` lines with **no quotes and no inline comments**
on the same line as a value. The bot's own hand-rolled `.env` loader (used
by `main.py` directly) is more forgiving, but keep `.env` in the simple
`KEY=value` form so both paths work identically.

## 4. Install the systemd units

```bash
sudo cp deploy/job-alert-bot.service /etc/systemd/system/
sudo cp deploy/job-alert-bot.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now job-alert-bot.timer
```

## 5. Verify

```bash
# Run once immediately to confirm it works end-to-end:
sudo systemctl start job-alert-bot.service
journalctl -u job-alert-bot.service -n 50 --no-pager

# Check the timer is scheduled:
systemctl list-timers job-alert-bot.timer
```

The timer fires hourly at :15 past the hour (`OnCalendar=*-*-* *:15:00`).
Each source module self-throttles against its own `min_interval_hours` (or,
for SerpAPI, the daily call budget) via the `source_runs` / `source_calls`
tables in the SQLite db, so it's safe for the timer to fire more often than
any individual source actually needs to be polled.

## Updating

```bash
ssh root@YOUR_VPS_IP
cd /root/job-alert-bot
git pull   # or re-scp changed files
sudo systemctl restart job-alert-bot.timer
```
