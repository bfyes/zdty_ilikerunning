# zdty-fabricate

A standalone Python tool for ZJU sports records. It runs on macOS, Linux, and Windows with Python 3.9+.

## Install

```bash
pip install -r requirements.txt
```

## Use

1. Login with ZJU CAS:

```bash
python3 zdty.py login
```

The browser opens the ZJU login page. After login, the script saves the token in `config.json`.

2. Check the login state:

```bash
python3 zdty.py check
```

3. Submit an existing sportId:

```bash
python3 zdty.py submit <sportId>
```

The script reads its `beginTime` from the server.

4. Submit a new sportId:

```bash
python3 zdty.py submit <sportId> "YYYY-MM-DD HH:MM:SS"
```

Use the sportId time. Submit after the exercise duration ends.

5. Preview a record locally:

```bash
python3 zdty.py show
```

The preview is saved in `records/`.

## Files

- `zdty.py` — daily commands: `login`, `check`, `show`, `submit`
- `zdty_fabricate.py` — record generator
- `zdty_sign.py` — request signing and submission
- `zdty_login.py` — ZJU CAS browser login
- `track_source.py` — track source data
- `cgapi/` — timestamp helper
- `config.example.json` — config template

## Notes

- Default distance: 3.00–3.20 km. Default pace: 6'40''–7'50''/km.
- The track uses the east stadium in GCJ-02.
- `submit` sends the record with `isValid=1` and `checkStatus=0`. The server review runs later.
- Each sportId maps to one record. `submit` updates that record.
- Run `python3 zdty.py login` when the server returns `code 2001`.
