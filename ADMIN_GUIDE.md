# GolfLeagueIQ — Administrator Guide

How to set up and run a league in GolfLeagueIQ. For what players see, give them the
[Player Guide](PLAYER_GUIDE.md).

---

## 1. Who can do what

| Role | What they can do |
|---|---|
| **Super Administrator** | Everything in every league. **The only person who can create or delete a league.** Appoints and removes League Administrators, searches all golfers, loads the US course list. |
| **League Administrator** | Everything inside their own league: roster, handicaps and quotas, rules, courses, schedule, league day, substitutes list and emails to players. Appointed by the Super Administrator. Cannot create new leagues. |
| **Player** | Signs up for dates, scores their group, and sees results, standings, messages and photos. Sees other players' names and handicaps, but **not** their email or phone number. |

Administrators see two extra tabs: **Courses** and **Administration**. The **League Day** tab shows
administrator buttons only to administrators.

> **New league?** Each league is a subscription, so only the Super Administrator can create one, on the
> **Administration** tab (section 10). League Administrators and players have no way to create a league.

---

## 2. Signing in for the first time

1. When the Super Administrator appoints you, you get an **invitation email**. Click its link.
2. GolfLeagueIQ opens and asks you to **choose a password** (at least 8 characters).
3. After that, sign in with your email address and that password.

If the link has expired, use **Forgot password?** on the sign-in page, or ask the Super Administrator
to press **Invite again**.

If you run more than one league, pick the league after you sign in. You can switch at any time with the
**league box at the top of the page**. Every tab shows the league chosen there.

---

## 3. Setting up a new season (checklist)

Do these in order the first time. Each step is explained below.

1. **Courses**: add the course(s) you play.
2. **Rules**: set Dogfight points, quotas, skins, entry fees, payouts and divisions.
3. **Roster**: upload or add your players, with handicaps and quotas.
4. **Invite** your players so they can sign in.
5. **Schedule**: create the season and the weekly playing dates.
6. **Substitutes**: build the substitute list (optional).

---

## 4. Courses (Courses tab)

A course must be on this tab before you can schedule it.

**Add a course from the US course list**
1. Type the course name or city, choose a state if you like, and press **Search**.
   Use **Search online** for newer courses that are not in the list.
2. Press **Add** next to the course.
3. A review form opens. **Compare every value with the club's scorecard**: par and handicap (stroke index)
   for each hole, and each tee's course rating, slope and par. Boxes outlined in red are missing or wrong,
   and duplicate hole handicaps are outlined too. Remove tees you don't play.
4. Press **Save course**. It now appears under *Courses you can schedule*.

**Enter a course by hand:** press **Enter 18 holes by hand** or **Enter 9 holes by hand** and fill in
the same form.

**Change a course:** press **Edit** next to it. Changes apply only to dates that have not started.
Rounds already played keep their results. If a *locked* date used the course, it is reopened: lock it
again and redo the pairings.

> Ratings, slopes and hole handicaps decide how many strokes each golfer gets, so take a minute to check them.

*Super Administrator only:* **Load / Update US course list** downloads about 15,700 US courses.

---

## 5. Competition rules (Rules tab)

Each change saves a new **rules version**. Changes apply to **future dates only**. Every playing date
keeps a copy of the rules it was played under, so past results never change.

| Section | What you set |
|---|---|
| **Dogfight points** | Points for triple bogey or worse, double bogey, bogey, par, birdie, eagle and albatross. Hole scoring basis: gross or net. |
| **Points quota** | Method: manual, fixed, handicap-based, rolling average, season average or performance. Base points (36 − handicap), rolling rounds, maximum change per round, and minimum and maximum quota. |
| **Skins** | Gross or net. Minimum qualifying score (par, birdie or eagle). Entire field or by division. Equal or weighted. Carryover on or off. Maximum net strokes per hole. |
| **Money & payouts** | Game and skins entry fees, payout by division or entire field, percent or fixed dollars, places (e.g. `50,30,20`), admin deduction per event, what happens to unawarded prizes (carryover or refund), and handicap allowance %. |
| **Divisions** | Based on handicap index, points quota or manual. One division per line: `Name, minimum, maximum`. Leave a value blank for open-ended. Plus handicaps are negative numbers. |

Press **Save rules**. Any warnings are shown, such as a net Dogfight setting that would give handicap
strokes twice.

> GolfLeagueIQ **records** money only. It never collects or pays out. Settle cash outside the app.

---

## 6. Roster (Roster tab)

**Upload a roster file** (.csv, .xlsx, .txt or .pdf)
1. Choose the file. To get the right layout, download a **Template** (PDF, XLSX, CSV or TXT).
2. Choose **Add & update players (initial setup)**. Later in the season, choose
   **Update handicaps & quotas only (maintenance)**.
3. Press **Preview**. Check the table: new players, players joining from another league, updates and errors.
4. Press **Apply import**.

Headers are matched flexibly: First/Last Name or Name ("Last, First" works), Email, Phone, GHIN Number,
Handicap Index (`+2.1` for a plus handicap), League Handicap, Points Quota and Division. Existing golfers
are matched by GHIN number, then email, then name. Any GolfLeagueIQ export can be imported again.

**Add one player:** fill in the *Add a player* boxes and press **Add player**. A player added with an
email gets an invitation email automatically.

**Edit a player:** type straight into the table (email, phone, GHIN, index, league handicap, quota or
division). Each box saves when you leave it, and a "Saved" message appears.

**Tees:** the **Tees** box sets the tees each player usually plays, for example *White* or *Gold*. It lists
the tee names on the courses your league plays. Every playing date then starts that player on those tees
(matched by name on that date's course). *Date's tees* means they play the tees you chose for the date.
A player can still pick other tees for one date at sign-up, and you can change them at sign-up or during
live scoring.

**Invite players to sign in**
- Roster uploads **do not** send emails. Afterwards, press
  **Email invitations to everyone not signed in yet**. That's up to 100 emails an hour.
- Use a player's **Invite** button to send or resend one invitation.

**Remove a player:** press **Remove**. Their past results are kept.

**Email players**
1. Tick players in the table, or use the box in the header row to select everyone.
2. Write a subject and message.
3. Press **Send to selected** or **Send to all active players**. Emails go by BCC, so players never see
   each other's addresses.
4. If no email server is set up, the message is saved as an in-app notice. You'll get an
   **Open in email app (BCC)** button and a **Copy addresses** button so you can send it yourself.

**Export:** the PDF, XLSX, CSV and TXT buttons at the top download the roster with handicaps.

---

## 7. Playing schedule (Schedule tab)

**Recurring weekly schedule**
1. Enter a name (e.g. *Wednesday Dogfight*).
2. Pick a season, or **+ New season…** and give it a name, start date and end date.
3. Choose the weekday, start time, course, tees and game (Dogfight, net or gross stroke play, or Stableford).
4. Optional: list dates to skip, such as holidays, as `YYYY-MM-DD`, separated by commas.
5. Press **Create schedule**. Every playing date in the season is created.

**Single date:** fill in *Add a single playing date* and press **Add date**.

**Change a whole schedule:** change the day or time in the *Recurring schedules* table and press
**Apply to future dates**. Only dates that haven't started move. If some dates would have to be removed,
you're asked first and registered golfers are notified.

**Change one date:** press **Change** next to it. You can change the name, date and time, course, tees
and **Max players**. When the field is full, later sign-ups go on a waiting list. Registered golfers are
notified when the date or time changes.

**Delete:** **Delete** next to a date, or next to a recurring schedule to remove all its upcoming dates.
Played dates are never deleted.

Everyone can download the dates to Apple, Google or Outlook calendars with **My calendar (.ics)**.

---

## 8. Substitutes (Substitutes tab)

- **Build the list:** choose a league member in *Add a league member to the list…*. To add someone new,
  add them on the Roster tab first.
- **Take someone off the list:** press **Take off the list**.
- When a player asks for a substitute, the substitutes and administrators are notified. Anyone on the list,
  or another member, can press **I'll play** to take the spot.
- Administrators can see substitutes' phone and email.

---

## 9. League day, step by step (League Day tab)

Pick the date in the box at the top. The bar shows where you are:
**1. Registration → 2. Handicaps & divisions → 3. Live play → 4. Results → 5. Approved → 6. Closed**

| Step | What you do |
|---|---|
| **1. Registration** | Players sign up themselves on the **Sign Up** tab until 12 noon the day before. You can press **Register all active members** to add everyone. |
| **2. Lock** | Press **Lock handicaps, quotas & divisions**. Each golfer's index, course and playing handicap, quota and division is frozen for the day. Player sign-up closes, but you can still add or remove players on the **Sign Up** page until play starts. |
| **Flights** (optional) | Enter a number and press **Equal flights** to split the field into equal-size flights. |
| **Pairings** | Choose **Random**, **Balanced (A/B/C/D)** or **Similar ability** and press **Generate pairings**. Groups and tee times (or shotgun holes) appear below. Press again to re-draw. |
| **3. Start** | Press **Start live play**. Scoring opens on the **Live Scoring** tab and on the groups' phones. |
| **4. Calculate** | When the round is done, press **Calculate results & payouts**. The payout report shows each game and skins pool, who won what, any incomplete scorecards, and a check that the money **reconciles to the cent**. |
| **5. Approve** | Press **Approve final results**. Prize money now appears on the **Prizes** tab. |
| **6. Close** | Press **Close playing date**. Statistics, season points and automatic quota adjustments are updated. |

### Phone scoring with QR codes

After pairings are made:
1. Press **Show QR codes**. There's one code per group, with the players' names and start time or hole.
2. **Print codes**, or show each group its own code. **Copy link** lets you text the link instead.
3. A player scans the code, taps their name (*Who is keeping score?*) and enters scores after each hole.
   **No account is needed.** One phone can score the whole group.
4. **Make new codes** cancels the old codes and links. New pairings also cancel them.

> Anyone with a group's code can enter that group's scores. Give each group only its own code.

Scoring works **without reception**. Scores are saved on the phone and sent when there's a signal.
The group must open its scorecard once while connected.

### Correcting a score

Until you press **Approve final results**, go to **Live Scoring**, choose the date and the
**Group** box, move to the hole with **‹ ›**, fix the score with **− +**, and press **Save hole**. Then press
**Calculate results & payouts** again.

### Players on different tees

Each player's course handicap is worked out on their own tees: slope, course rating and par of those tees
(World Handicap System), so players on longer and shorter tees compete fairly in the same game.
- **Sign Up page:** in the *Administrator* box, each player has a **Tees** box. Change it at any time until
  results are calculated.
- **Live Scoring:** each player's line has a **Tees** box. Changing it during play works out that player's
  handicap again, and their strokes, net scores and points follow. Their quota and division stay as locked.
  When a group plays different tees, each player's line shows their own yardage.
- **League Day:** the *Field* table shows everyone's tees.

### Reports

On League Day, download **Registrations, Pairings, Results, Skins** and **Payouts** as PDF, XLSX, CSV or TXT.

---

## 10. Super Administrator (Administration tab)

**Create a league** (Super Administrator only): enter the league name, choose its type (League, Golf group
or Association) and plan (Golf Group 25, Golf League 100 or Golf Association 200 golfers). Add the League
Administrator's email and name, then press **Create league**. They get an invitation email. If the email
already has an account, that golfer is appointed.

**For each league you can:**
- **Open league**: go straight to its roster.
- **Add League Administrator**: by email and name.
- **Invite again**: for an administrator who hasn't signed in yet.
- **Remove administrator**: they stay on the roster as a player.
- **Delete league**: you must type the league's name to confirm. This permanently removes its roster,
  schedule, scores, prize money, messages and photos, and **cannot be undone**. Golfers keep their
  accounts and other leagues.

**All golfers:** search by name or email across every league. From the results you can
**Make League Administrator of…** any league, or **Delete account**. Golfers with playing history can't
be deleted.

League Administrators see a **My leagues** page here instead, listing the leagues they run. To get a new
league, or to add or remove a League Administrator, they contact the Super Administrator.

---

## 11. Common questions

| Question | Answer |
|---|---|
| How do I start a second league? | Ask the Super Administrator. Only they can create leagues. |
| A player didn't get the invitation | Check their email on the Roster tab, then press **Invite**. Ask them to check spam. |
| "That email link has expired" | Press **Invite** again, or have them use **Forgot password?** |
| A player says they can't sign in | They must use the email address that is on the roster. An address on no roster gets no access. |
| A player can't sign up | Sign-up closes at 12 noon the day before, or when you lock the date. You can still sign them up yourself at any time until play starts: on the **Sign Up** page, choose them under *Administrator* and press **Sign up player**. After locking they get a handicap and quota and join a group. |
| A phone shows "waiting to send" | The scores are safe on the phone. They are sent when it has a connection, and tapping the badge sends them now. |
| "Scoring has not opened yet" on a phone | Press **Start live play** on League Day. |
| Points or statistics haven't updated | They count only **closed** dates. Finish Approve and Close on League Day. |
| A player wants their own figures | They're on **My Page**: handicap, rounds, points vs quota, skins and a private money summary. |
