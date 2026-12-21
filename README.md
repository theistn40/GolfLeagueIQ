# GolfLeagueIQ

Golf league, group & competition management, built from the architecture in `GolfLeagueIQ.txt`
(Revision 2). It is a Python/FastAPI backend with a mobile-first web app (installable PWA).

**How to use it:** [Administrator Guide](ADMIN_GUIDE.md) · [Player Guide](PLAYER_GUIDE.md)

## Quick start (Windows / PyCharm)

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m golfleagueiq.seed --play   # demo league: 48 golfers, a scored Dogfight round
.\.venv\Scripts\python.exe main.py                       # http://127.0.0.1:8000  (API docs: /docs)
.\.venv\Scripts\python.exe -m pytest                     # 76 tests
```

Demo sign-in IDs: `1` League Administrator, `2` GolfLeagueIQ Super Administrator, `3` a player.
In development, the caller is identified by the `X-User-Id` header, accepted only from the computer running the server. Set `AUTH_MODE=supabase` for real
sign-in (email and password, through your Supabase project).

## Administrators

| Who | Can do |
|---|---|
| **GolfLeagueIQ Super Administrator** | Everything in every league. *Administration* tab: create leagues, appoint/remove League Administrators, search all golfers, delete accounts without history |
| **League Administrator** (appointed by the Super Administrator) | In their league: add, edit and remove players; assign handicaps and quotas; upload rosters; email players; set up, change and delete playing dates and recurring schedules; rules; league day |
| Player | Own profile; sees other players' names and handicaps, but **not their email or phone** |

Only the Super Administrator can create a league (*Administration* tab, `POST /api/admin/organizations`).
There is no self-service league creation, because each league is a paid subscription.

**Training slides.** The *Administration* tab (administrators only) has a **Training slides** button that opens the
League Administrator deck in a pop-up, with a *Download PowerPoint* button. The files are in `golfleagueiq/training/`
and are served only through `/api/admin/training`, never as public web files. After changing the deck, replace
`league-admin-training.pptx` and export the slides again from PowerPoint (*File → Export → PNG*, all slides), saved as
`slide01.png`, `slide02.png`, …

The first Super Administrator is created on the server (never through the API):

```powershell
.\.venv\Scripts\python.exe -m golfleagueiq.manage make-superadmin you@example.com First Last
.\.venv\Scripts\python.exe -m golfleagueiq.manage list-superadmins
```

**Email:** set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` to send directly
(BCC). Without SMTP, the message is saved as an in-app notice and the administrator gets an
"Open in email app" link with the addresses in BCC.

> **This machine:** Windows Application Control blocks SQLAlchemy's compiled DLLs. SQLAlchemy was
> reinstalled as pure Python. If you reinstall it, run this first:
> `$env:DISABLE_SQLALCHEMY_CEXT="1"; pip install --force-reinstall --no-binary sqlalchemy sqlalchemy`

## Layout

| Path | Architecture section |
|---|---|
| `golfleagueiq/engine/` | **Master Golf Scoring Engine** (§16). Pure Python with no database. |
| `engine/handicap.py` | Course and playing handicap (WHS), stroke allocation by stroke index, plus handicaps, 9 holes (§5) |
| `engine/dogfight.py` | Configurable hole points, gross or net, double-compensation warning (§7) |
| `engine/quota.py` | Quota methods: manual, fixed, handicap-based, rolling and season average, performance, plus max adjustment and min/max limits (§7) |
| `engine/skins.py` | Full-field skins: minimum qualifying score, ties cut, carryover, weighting, net stroke cap, provisional holes, hole-in-one (§9) |
| `engine/payouts.py` | Integer-cent prize pools: percent or fixed payouts, ties, unequal divisions, deductions, reconciliation (§8) |
| `engine/divisions.py` | Range divisions and equal-size auto flights (§6) |
| `engine/competitions.py` | Plug-in game registry: gross, net, Dogfight, Stableford, best ball, match play (§16) |
| `engine/pairings.py` | Random, similar or balanced groups; tee times or shotgun (with A/B groups) |
| `engine/statistics.py` | Personal statistics and season standings: min rounds, dropped rounds (§12–13) |
| `engine/calendar.py` | Conflict detection, recurring dates, `.ics` export for Apple, Google and Outlook (§3) |
| `golfleagueiq/models.py` | Multi-tenant database (§18). Money is stored in cents, rules are snapshotted per event, day-of-play values are frozen. |
| `golfleagueiq/services/league_day.py` | The 12-step league day workflow (§10) |
| `golfleagueiq/fileio/` | **Player and handicap import/export: .csv, .xlsx, .txt, .pdf** |
| `golfleagueiq/security.py` | Roles and capabilities, tenant isolation, Supabase JWT, audit log (§19) |
| `golfleagueiq/api/` | REST API (FastAPI) |
| `golfleagueiq/web/` | Mobile-first PWA: dashboard, roster, league day, live scoring, leaderboards, rules |
| `supabase/rls_policies.sql` | PostgreSQL Row Level Security for direct Supabase access |

## Player and handicap import/export

- **Initial setup:** On the Roster screen, choose *Add & update players*, then **Preview** and **Apply**.
  Existing golfers are matched by GHIN number, then email, then name. A golfer who already plays
  in another league joins this one with the same universal profile.
- **Maintenance:** Choose *Update handicaps & quotas only*. The file needs only `GHIN` (or a name)
  and `Handicap Index` and/or `Quota`.
- Headers are matched flexibly: `First Name`/`Last Name` or `Name` ("Last, First" also works),
  `GHIN #`, `Handicap Index`/`HI`/`Index` (`+2.1` = plus handicap), `League Handicap`, `Quota`,
  `Division`, `Email`, `Phone`.
- PDF import reads text positions with pypdfium2, so empty cells stay in the right columns.
  Every export (PDF, XLSX, CSV, TXT) can be imported again.
- Download a template from the Roster screen or from `GET /api/organizations/{id}/roster/template`.

## Golf course database

Administrators add courses on the **Courses** tab: search, check the scorecard, save. The data comes from
[OpenGolfAPI](https://opengolfapi.org):

- **Course list:** about 15,700 US courses from the [GitHub release](https://github.com/opengolfapi/data/releases).
  Load or update it with *Update US course list* (Super Administrator) or:
  `.\.venv\Scripts\python.exe -m golfleagueiq.manage load-courses`
- **Tees, ratings, slopes and yardages:** fetched from the live API for the one course being added (500 requests a day).
- Missing values are left blank and marked, never guessed. Courses can also be entered by hand.
- **License:** ODbL 1.0. Keep the credit "© OpenStreetMap contributors (ODbL 1.0) via OpenGolfAPI" visible. If you
  publish a database built from this data, it must be shared under the same license.
- Only course data is read. No golfer or league data is sent to OpenGolfAPI.

Saved courses can be edited on the same tab. If a round has already started on the course, the old version is kept
for that round and a new version is used for dates that have not started.

## Pages for players

| Page | What it shows |
| --- | --- |
| Info | The latest round (live while it is being played), every player's all-time low score from lowest to highest, and the Dougie Award: the highest score in the last finished round |
| Sign Up | Next week's playing dates. Sign-up and cancelling close at 12 noon the day before play (administrators can still change the field) |
| Live Scoring, Leaderboard | Scoring during the round, and the leaderboard for the day's play |
| Scores | Hole-by-hole scores for any date played |
| Points, Prizes, Statistics | Season standings, approved prize money, and player statistics from closed rounds |
| Substitutes | A player who can't play asks for a substitute; anyone on the substitute list (or another member) takes the spot. Administrators keep the list |
| Messages | League message board, plus notices sent to the player |
| Photos | Shared league photos. Uploads are re-saved without location data |

On the **Administration** page the GolfLeagueIQ Super Administrator sees every league: create or delete a league (typing its name to confirm), and add or remove League Administrators, including making any golfer from the golfer search a League Administrator. A League Administrator sees only the leagues they run. Deleting a league removes its roster, schedule, scores, prize money, messages and photos; golfers keep their accounts and other leagues.

**League privacy.** Each league sees only its own players, results, messages and photos. A golfer in several leagues chooses one after signing in (and can switch with the box at the top); My Page shows the chosen league only, but still flags a date that clashes with another of the golfer's leagues. League Administrators add players by name and email; only the Super Administrator can add a golfer by account number. The Super Administrator's *All golfers* list on the Administration page covers every account.

With `AUTH_MODE=supabase` players sign in with their email address and a password (see *Sign-in* below). With
`AUTH_MODE=dev` the sign-in page accepts an email address or golfer ID, from the computer running the server only.

## Supabase

1. Fill in the private `.env` file in the project folder (it is never sent to GitHub). Each line says where the value is in Supabase.
2. Run `.\.venv\Scripts\python.exe -m golfleagueiq.supabase_setup`. It creates the tables in your Supabase project,
   applies `supabase/rls_policies.sql` and checks that every table is locked. Safe to run again.
3. Copy your data across: `.\.venv\Scripts\python.exe -m golfleagueiq.copy_to_supabase`. Everything is copied in one
   step with the same ID numbers, and the row counts are checked. It refuses if Supabase already has data; add `--replace`
   to overwrite Supabase's copy with the one on this computer (the local file is only read).
4. `USE_SUPABASE=yes` in `.env` switches GolfLeagueIQ to Supabase; `AUTH_MODE=supabase` turns on the real sign-in.

The security rules lock every table against Supabase's Data API (which anyone with the publishable key can call); only
GolfLeagueIQ's server, connecting as the database owner, reads and writes data. The server re-applies the rules each time
it starts on Supabase, so new tables are locked too. The database driver is pg8000 (pure Python), because this PC's
security settings block compiled drivers.

### Sign-in

Players use the email address their league has for them. *First time? Create your password* sends a confirmation
email; after they click it, GolfLeagueIQ matches the account to their roster entry by that confirmed address. An address
that is on no roster gets no access. *Forgot password?* emails a reset link. The server checks each sign-in with Supabase
(it needs no secret key), so only the project address and publishable key are needed.

**Invitations.** Appointing a League Administrator (also when creating a league) and adding a player with an email
send them an invitation email automatically. Its link signs them in and asks them to choose a password. Roster uploads
do not send emails; use *Email invitations to everyone not signed in yet* on the Roster page, or a person's *Invite*
button, to send (or resend) them. The emails are sent by Supabase through its email settings, using the publishable
key only, and count toward the hourly email limit set under **Authentication → Rate Limits**. To change the wording,
edit the **Confirm signup** and **Magic Link** templates under **Authentication → Emails**.

In Supabase, under **Authentication → URL Configuration**, set **Site URL** to the address players use (for example the
Render address) and add `http://127.0.0.1:8000/**` to **Redirect URLs** for use on this computer. Supabase's built-in
email service sends only a few emails an hour: before inviting a whole league, connect your own email service under
**Authentication → Emails → SMTP Settings**.

## Hosting (Heroku)

The `Procfile` and `.python-version` tell Heroku how to run GolfLeagueIQ. Set these config vars on the app
(`heroku config:set ... -a golfleagueiq`): `USE_SUPABASE=yes`, `AUTH_MODE=supabase`, `PUBLIC_URL` (the app's https
address), and `SUPABASE_DB_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY` from `.env`. Deploy with `git push heroku main`.
A hosted copy refuses to start unless `AUTH_MODE=supabase`.

## Hosting (Render)

`render.yaml` describes the web service. In Render choose **New → Blueprint**, pick the GitHub repository, and paste
`SUPABASE_DB_URL`, `SUPABASE_URL` and `SUPABASE_ANON_KEY` from `.env` when asked. QR codes then use the Render address
automatically. A hosted copy refuses to start unless `AUTH_MODE=supabase`.

## Phone scoring for players

1. Start the server with `.\.venv\Scripts\python.exe main.py --phones`. Phones must be on the same Wi-Fi.
2. On **League Day**, generate the pairings, then press **Show QR codes** (or print them).
3. A player scans the group's code, taps their name, and enters scores after each hole. No account is needed.

A code opens one group's scorecard on one date, plus the leaderboard, and nothing else. *Make new codes* or new pairings
end the old ones. For use on the course over mobile data, host the app (see *Hosting*); set `PUBLIC_URL` only if you give it your own
web address.

## Scoring without reception

Scores are saved on the device first and sent when there is a connection. Totals, net and points keep working
offline. Open the playing group once while connected. Reopening the page offline on a phone needs an HTTPS site.

## League day API flow

`POST /api/organizations/{org}/events` → `POST /api/events/{id}/registrations` → `/lock` →
`/flights` (optional) → `/pairings` → `/start` → `PUT /scores` (batch, idempotent, offline-safe) →
`GET /leaderboard` → `/calculate` → `/approve` → `/close` (statistics, quota adjustments, treasurer records).
Reports: `GET /api/events/{id}/reports/{registrations|pairings|results|skins|payouts}?format=pdf|xlsx|csv|txt`.

## Not yet built (needs commercial agreements or later phases)

- **GHIN integration:** a USGA license is required. Handicaps come from import or manual entry for now.
- **Stripe subscriptions:** plan limits are enforced, but billing is not connected.
- **Money is accounting only.** GolfLeagueIQ never holds or moves player funds (§14 compliance note).
- React/TypeScript and React Native front ends, Supabase Realtime push (leaderboards poll every 15 seconds),
  email/SMS delivery, and Alembic migrations (tables are created automatically at startup).
