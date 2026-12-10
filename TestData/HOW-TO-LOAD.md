# How to load the TestData (Windows, step by step)

These steps load the banking test data into Parley at **https://universal-transformer.onrender.com**.
You run them on your own computer; nothing needs to be installed on Render.

## Before the first time

1. **Python** is installed (3.10 or newer, from python.org, with "Add Python to PATH" ticked).
   Check in PowerShell: `python --version`
2. **Git** is installed. Check: `git --version`
3. An **approver user** exists in Parley (Admin › Users › Add user, role **approver**).
   Every integration and reference table needs a second person's approval, and the admin can't
   approve their own changes.

## Steps

**1. Open PowerShell** (Start menu › PowerShell). Don't stay in `C:\WINDOWS\system32`: Windows
doesn't allow creating files there.

**2. Go to the work folder and get the latest code**

First time (the folder must be empty):
```
cd C:\WorkRepo\transformer
git clone https://github.com/singhai1091/universal-transformer.git .
pip install httpx
```

Every time after that:
```
cd C:\WorkRepo\transformer
git pull
```

**3. Wake Parley up.** Open https://universal-transformer.onrender.com in the browser and wait until
the sign-in page shows (the free plan sleeps when unused; waking can take about a minute).

**4. Give the script the two sign-ins** (in the same PowerShell window; keep the single quotes):
```
$env:PARLEY_PASSWORD = '<admin password>'
$env:PARLEY_APPROVER_USER = '<approver username>'
$env:PARLEY_APPROVER_PASSWORD = '<approver password>'
```
Use the approver's current password (the one set at their first sign-in, if they changed it).
These values last only until the PowerShell window is closed; they are never saved in the repo.

**5. Load the data**
```
python TestData/load.py --url https://universal-transformer.onrender.com
```

## What you should see

- Reference tables and integrations: `proposed`, then `approved by <approver>`.
- Each message with a code:
  - `200`: processed
  - `202`: the KYC form without a passport number, waiting for review (expected)
  - `409`: the repeated payment batch, rejected as a duplicate (expected)
  - `422`: the invalid currency and the MT103 without a reference, rejected (expected)
- Matching: `200`.

Then sign in to Parley as admin and look at the **Dashboard** (Business row), **Map**,
**Admin › Approvals › Documents** and **Matching**.

## Running it again

- To load changed integrations or tables **without sending the messages again**:
  ```
  python TestData/load.py --url https://universal-transformer.onrender.com --skip-messages --skip-matching
  ```
- Without `--skip-messages`, all messages are sent again and the dashboard counts grow.
- Integrations and tables that are already live and unchanged are skipped automatically.
- Send messages for some integrations only:
  ```
  python TestData/load.py --url https://universal-transformer.onrender.com --skip-tables --skip-integrations --skip-matching --only td-channel-payments td-swift-mt103
  ```

## If something goes wrong

| Message | What to do |
|---|---|
| `could not create work tree dir ... Permission denied` | You are in `C:\WINDOWS\system32`. Run `cd C:\WorkRepo\transformer` first. |
| `'python' is not recognized` | Install Python with "Add Python to PATH", open a new PowerShell window. |
| `--url must be your Parley address` | Use `https://universal-transformer.onrender.com`, not a placeholder. |
| `Can't reach ...` or a timeout | Open the site in the browser, wait for the sign-in page, run step 5 again. |
| `sign-in as ... failed` | A username or password is wrong: run the three lines of step 4 again. |
| `uses two-factor sign-in` | The script can't use a user with 2FA; use another user or turn 2FA off for it. |
| `Waiting for approval: ...` | Approve the changes in Admin › Approvals, then run step 5 with `--skip-tables`. |

## Changing the data

See [README.md](README.md): edit files in `messages/` or `integrations/`, or the lists in
`tools/make_messages.py`, then load again.
