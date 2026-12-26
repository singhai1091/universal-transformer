# Parley licences (roadmap item 11)

Internal: for Parley's owner. Customers get the installation guide's licence section, not this page.

## How it works

- Parley **does not start** without a valid licence file. It is checked on the customer's server, offline, against
  the public keys in `app/licence_keys.py`; Parley never calls out to check it.
- While running it is checked every minute. When it ends (after any grace days written in the file), Parley
  **stops**: messages are refused with 503, background jobs and queue workers pause, and the screens show only a
  stop page where an administrator uploads the renewal. Nothing stored is lost; processing resumes at once.
- Warnings on every screen start 30 days before the end.
- A licence changed by hand, signed by an unknown key, not started yet or ended is refused, with the reason in the
  log and on Admin › Licence.
- Admin › Licence shows the licence, the servers running Parley now (each process reports every 30 seconds,
  table `instances`), and other licence files found and why they aren't used. Going over the instances allowed
  shows a warning; it doesn't stop Parley.
- Where Parley looks (newest end date wins): `UT_LICENCE` (the text, from the environment or the secrets manager),
  `UT_LICENCE_FILE`, otherwise `/etc/parley/parley-licence.json` then `./licence/parley-licence.json`, and the
  licence uploaded in Admin › Licence (kept in the database).

## The licence file

JSON signed with Ed25519: the customer, edition (starter, business, enterprise, development), environments
(production and test), instances per environment, add-ons, start and end dates, grace days, support end, notes.

| Edition | Environments | Instances per environment |
|---|---|---|
| Starter | 1 production + 1 test | 2 |
| Business | 1 production + 3 test | 4 |
| Enterprise | any | any |
| Development | test only (refused where `PARLEY_ENV=production`) | any |

What each edition switches on (feature gates) is the next phase of item 11; today every licence runs every feature.

## One-time set-up: your signing key

On your own computer, from the repository:

```bash
python tools/licence/keygen.py --key-id parley-1
```

- It asks for a passphrase and writes the **private key** to `~/.parley/licence-signing-key.pem`. Keep the file and
  the passphrase in your password manager, with an offline backup. Anyone with both can issue licences. It refuses
  to write the key inside the repository. Never commit it, e-mail it or paste it into a chat.
- It adds the **public key** to `app/licence_keys.py`. Commit that file; releases from then on accept your licences.

## Issuing a licence

```bash
python tools/licence/issue.py --key ~/.parley/licence-signing-key.pem --key-id parley-1 \
  --customer "Example Bank Ltd" --edition business --expires 2027-12-31 --out example-bank-licence.json
python tools/licence/issue.py --verify example-bank-licence.json
```

Options: `--starts`, `--grace-days` (default 0: Parley stops the day after the end date), `--production`, `--test`,
`--instances` (defaults by edition), `--addons reference-hub`, `--support-until`, `--notes`, `--id`.

The customer installs it as `/etc/parley/parley-licence.json`, the Kubernetes Secret `parley-licence`, Compose's
`deployment/config/parley-licence.json`, or uploads it in Admin › Licence. To renew, issue a new file with a later
end date; they upload it before the old one ends.

## Development, tests and the demo

- The development key's private half is `tests/licence/dev-signing-key.pem`: never in the image or offline bundle,
  and its licences are refused where `PARLEY_ENV=production`. `python tests/licence/dev.py --days 30` issues one.
- The tests and CI issue a fresh development licence for each run.
- `licence/parley-licence.json` is a development licence for local runs and the Render demo (ends 2027-06-30;
  reissue with `python tests/licence/dev.py --expires <date> --id LIC-DEV-DEMO --customer "Parley demo and development" > licence/parley-licence.json`).
  It is kept out of the image (`.dockerignore`) and the offline bundle.

## Limits to know

The check protects against honest mistakes and is backed by the contract and the LICENSE file. Anyone with the
source could remove it, so customers get the signed image or offline bundle, never the repository. The repository
is public for now; making it private, replacing the development key and creating the production key are roadmap
item 11.4, to do before the first customer.
