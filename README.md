# ilikerunning

A standalone Python tool for ZJU sports records. It runs on macOS, Linux, and Windows with Python 3.9+.

## Install

```bash
pip install -r requirements.txt
```

## Config

Copy `config.example.json` to `config.json`. `config.json` stays local and is ignored by git.

Fields:

- `token`, `secret`, `xh`, `exp` — filled by `python3 zdty.py login`
- `tableName` — current term value, e.g. `202601`
- `phone_version`, `athlete_name`, `imei` — your device and profile values

## Use

1. Login with ZJU CAS:

```bash
python3 zdty.py login
```

The browser opens the ZJU login page. After login, the script saves token, secret, xh and exp into `config.json`.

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

Use the sportId issue time. Submit after the exercise duration ends.

5. Preview a record locally:

```bash
python3 zdty.py show
```

The preview is saved in `records/`.

6. Run offline tests:

```bash
python3 -m unittest discover -s tests
```

## Files

- `zdty.py` — daily commands: `login`, `check`, `show`, `submit`
- `zdty_fabricate.py` — record generator
- `zdty_sign.py` — request signing and submission
- `zdty_login.py` — ZJU CAS browser login
- `track_source.py` — track source data
- `cgapi/` — timestamp helper
- `tests/` — offline tests
- `config.example.json` — config template

## Notes

- Default distance: 3.00–3.20 km. Default pace: 6'40''–7'50''/km.
- The track uses the east stadium in GCJ-02.
- `submit` sends the record with `isValid=1` and `checkStatus=0`. The server review runs later.
- Each sportId maps to one record. `submit` updates that record.
- Run `python3 zdty.py login` when the server returns `code 2001`.
- Request signing and submission use Python `urllib`.
- `cgapi/libAMapSDK_Location_v6_6_0.so` SHA256: `0c6e687c3095c8179e47c9d53f38e9b1a3244961cacce2c99fb661f606f899d9`.

## License

MIT License for this project's source files; see [LICENSE](LICENSE).
The `cgapi/` binary belongs to its original authors; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
