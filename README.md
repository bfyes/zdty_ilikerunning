# ilikerunning

A standalone Python tool for ZJU sports records. It runs on macOS, Linux, and Windows with Python 3.9+.

## Install

```bash
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium
```

On Windows, use `py -3` for Python commands.

## Config

Copy `config.example.json` to `config.json`. `config.json` stays local and is ignored by git.

Fields:

- `token`, `secret`, `xh`, `exp` — filled by `python3 scripts/zdty.py login`
- `tableName` — current term value, e.g. `202601`
- `phone_version`, `athlete_name`, `imei` — your device and profile values

## Interactive CLI

```bash
python3 run.py
```

The interactive menu uses English and provides:

1. Login with ZJU CAS
2. Check session
3. Show current term summary
4. List current term records
5. List history records
6. Show averages for a date range
7. Submit an existing sportId
8. Submit a sportId with beginTime
9. Preview a local record
10. Claim a new sportId
11. Generate a local preview UUID
0. Quit

Record output includes id, beginTime, status, stepCount, stepMinute, odometer and pace.

## Direct Commands

```bash
python3 scripts/zdty.py login
python3 scripts/zdty.py check
python3 scripts/zdty.py submit <sportId>
python3 scripts/zdty.py submit <sportId> "YYYY-MM-DD HH:MM:SS"
python3 scripts/zdty.py show
```

Use the sportId issue time for a new sportId. Submit after the exercise duration ends.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Files

- `run.py` — English interactive CLI
- `scripts/zdty.py` — command-line entry point: `login`, `check`, `show`, `submit`
- `scripts/generate.py` — record generator
- `scripts/sign.py` — request signing and submission
- `scripts/login.py` — ZJU CAS browser login
- `scripts/track.py` — track source data
- `tests/` — offline tests
- `config.example.json` — config template

## Notes

- Default distance: 3.00–3.20 km. Default pace: 6'40''–7'50''/km. Default cadence: 132–148 steps/min with small per-record jitter.
- The track uses the east stadium in GCJ-02.
- `submit` sends the record with `isValid=1` and `checkStatus=0`. The server review runs later.
- Each sportId maps to one record. `submit` updates that record.
- Run `python3 scripts/zdty.py login` when the server returns `code 2001`.
- Use a trusted network for the HTTP API.
- Request signing, timestamp and submission use pure Python.

## License

MIT License for this project's source files; see [LICENSE](LICENSE).
