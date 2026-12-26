"""Public keys that sign Parley licences (roadmap item 11).

These are PUBLIC keys: they can only check a licence, never make one, so they are safe in the source. The private
keys stay with Parley's owner, outside Git (tools/licence/keygen.py).

- production: True  - licences signed with this key are accepted everywhere.
- production: False - development and demo licences: accepted only when PARLEY_ENV is not production. The private
  key is kept with the tests (tests/licence/), which are never shipped in the image or the offline bundle.
"""

KEYS: dict[str, dict] = {
    "parley-dev-1": {"key": "iEEAG/9VVOt/5eyMMvfpp2yqhAhnG3Hp+whtbopJ9aM=", "production": False},
    # tools/licence/keygen.py adds the production key here, for example:
    # "parley-1": {"key": "<public key>", "production": True},
}
